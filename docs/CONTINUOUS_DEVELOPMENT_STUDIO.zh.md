# AI Self-Media Tools · Studio v2 → v5.3.0 连续开发与架构交接文档（中文版）

[English Version](CONTINUOUS_DEVELOPMENT_STUDIO.en.md) · [返回文档索引](index.md) · [历史开发记录（v1.x）](CONTINUOUS_DEVELOPMENT.md) · [项目主说明（中文）](../README.md)

## 5.3.0 先核对口播和画面，再分配算力

知识讲解优先用 Remotion 展示步骤、口令、对比与出处。逐场核对 `headline`（屏幕标题）、`narration`（带标点的完整口播）与 `anchor`（原句中的连续短语）。SRT 和配音只取口播。开头 3 秒点明后果、反差或缺失信息，拒绝标题硬拼、重复段落、空泛教程腔和无效道别。画面与信息必须持续推进，间隔不得超过 3.5 秒。

用 `studio_strategy` 的 `recommend` 查看 `pre_analysis_report.creative_pools`。每个账号从 6 种叙事原型和 8 种开场角度中选取组合。14 天内排除上次已核验交付的原型。只有能关联到本号作品的近期实测播放量才影响开场权重，无数据时等权。检查点和交付证据须保留 `retention`。

配音默认走 Edge-TTS。检查长停顿处理、词级或短语级字幕、转场音效和 −14 LUFS 成片响度。高表现力人声与数字人均需独立授权及可用适配。数字人忙、未配置或超时时保留纯演示。按[配音与主播接入说明](STUDIO_VOICE_BRIDGE.zh.md)核实实际引擎与主播状态，不能把模拟结果报成真人实测。

### 从 5.2.7 升级与复验

1. 在 `cinema_script.py` 中，旧三段旁白只是兼容输入。新分镜先写完整口播，再逐字摘出锚点。修订只改失败字段，保持已过审画面和台词。`retention_required` 的 `pasted_label`、`empty_hook`、`empty_filler`、`repeated_sentence` 分别要求检查无标点拼接、空洞提问、客套话与重复句。复用旧检查点前先验证原摘要和字段，再编译新分镜。
2. `retention.py` 只读已核验的同账号归档。对照 `qc.retention` 和 `creative_pools` 里的 `recent_archetypes`、`measured_works`、`hook_weights`。同号近 14 天优先选使用较少的原型，禁止紧邻重复。钩子权重来自近 30 天能按账号和作品编号关联的播放观测，使用对数平滑并设上限。权重只表达创作偏好，不代表实测留存率或推荐效果。旧周报未记录这些字段时用 `recommend` 看实时建议，待下次正式复盘再记录新快照。
3. 新版知识演示的对照验收可沿用“AI 推荐报告找不到原文”这类同题案例。逐句对照 `script.md`、`captions.srt`、合成片声轨与实际画面。开场复核三秒内的问题，示范段抄下完整口令，对比段检查原句、限定词与结论。按 `cinema_evidence.json` 中的 `visual_sync` 对照实际抽帧、逐场语义分、可读性和新信息。看不到图像、画文无关或低于 0.72 均不放行。独立核验下载内容。对照测试只能证明本次制品，不能推断观看留存提升。
4. 新排单的 `schedule_due` 是分钟对齐的 Unix 秒数，`schedule_timezone` 随清单冻结。两阶段必须一致，禁止用改时区重放已领取的视频。只接受所选时区 18:00 至次日 05:55 的排单，夏令时跳过或重复的本地时刻须重新选择。旧排单没有这些字段时保留原有准入窗口。离线复验须覆盖默认排单、自选时间、明确北京时间、撤销、忙碌礼让、过期与重复领取。
5. 不用制作任务探测数字人。主播、配音适配验证和主链交付分别记录。未使用主播时检查 `presenter.state`，不补报数字人成功。核对生成式视频的锁、租约和最终电源证据。数字人合法接管标为 `shared_reused`，禁止关机。

### 仅适用于 Wan 镜头的制作要求

机位由导演统一为平视。分镜写清主体、起姿、一个动作和终态。极端机位在渲染前拦截。姿态未过时，查看首帧回执的 `pose_reason`。两次重绘按子因逐次纠偏，核对各次 `prompt_sha256` 不同、`brief_sha256` 一致。

新生产的 `motion.prop_id` 标识人物 `person` 或宠物 `pet`。明确主体、当句痛点带来的情绪和可见的环境原因。禁止用无关转头填充背景。每镜只做一个清晰动作，不要求手部或道具位移。旧版推、举道具的分镜指令不可用于新生产。口播负责讲解，图表、文字与软件界面由 Remotion 叠加。

Wan 每镜原生 49 帧，16 fps，时长 3.0625 秒。第 0 帧核对起姿。仅 `person` 和 `pet` 允许动作自然减速收尾，肩膀可随主体自然转动。第 24 帧须明显向目标推进或已基本到位，旧版物体镜头仍须显示明确的中间位移。第 48 帧须在目标姿态稳住。另从第 0 帧起每隔 6 帧均匀取样，共 9 帧。合成后复核转场未遮住动作尾帧。动作方向错误、回摆、闪烁、畸变、漂移或仅靠运镜制造位移均拒绝。三帧无法证明帧间从未回摆。体态、动作、连续性各须达到 8.5，所有布尔项均须通过。

核对实际提交的图生视频工作流。运行时 `_graph` 将 `VAEDecodeTiled.temporal_size` 设为 64，让 49 帧在一个时间窗内解码，同时保留空间分块。输出仍为 49 帧。排查周期性闪烁时，比较静止背景在第 12、24、36 帧与前一帧的亮度变化。不要替换审片帧。重绘只能改生成提示，审片依据保持冻结。

日常批次仅有一个真人转头动态镜头时，先生成一次，未通过时最多定向重绘三次。双眼在末帧须稳定直视镜头。只修正生成提示，所有轮次沿用原始审片目标。其他动态镜头与首帧各最多重绘两次。动态重绘仍受全批四次上限和剩余时间限制，通过即停。

预算按整段开机窗口核对。先从总时长留出释放租约后等待关机的时间。租约内只预留一次清退时间，取租约时长的 20% 与 60 秒中的较小值。重绘准入、推理、审片与清退线程共用同一工作截止时间。不得把释放租约当成已经关机。

## 5.3.0 先看选题，再确认制作

1. 业主在 Magic 主直聊发送“开始全平台自媒体”或“开始今日自媒体”。入口只用 `studio_strategy` 的 `action=preview` 读取周策略、北京时间排期和可用备选。核对每个账号的标题、分层和来源。无分层记录时标为周策略未分层。此时未开卡、未建稿、未入队。
2. 对当前清单可回复“确认开始制作”，或“把公众号和知乎换成选题 #8，其余确认开始制作”。后者只替换两个账号，要求该版本已获正式制作授权且官网材料核验通过。研究卡、备选标题和确认消息本身不能代替来源与授权。缺证、授权过期、账号不在排期或涉及萌宠替换时拒绝该请求，不自动改用原题。
3. 清单限 30 分钟且不跨北京时间日期。新清单替代旧清单，确认后不得重复使用。原生入口把 `plan_digest` 和可选 `account_overrides` 传给原有工具，服务端按账号读取核准版本并核对实际排期。确认后必须收到 32 位工作流号才可称已启动。聊天断线不会取消在途制作。
4. 本人主直聊“授权选题 #8 正式制作”只核验已批准且有官方依据的卡片并登记授权，不启动制作。需重新索取清单后再确认。裸标题与口头确认不能补齐缺失证据。

### 立即制作或夜间制作

- **立即制作**。本人主直聊回复“确认开始制作”“好的，确认开始制作”“可以，开始制作”或“立即开始制作”。一次可指定多个不同选题，例如“把公众号和知乎换成选题 #8，掘金换成选题 #9，其余确认开始制作”。同一账号不能重复指定。逐题核对版本、官方来源与制作授权，萌宠账号独立。否定句、群聊、转发和引用均无效。
- **夜间制作**。日常清单回复“确认今晚制作”，默认按 `America/Los_Angeles` 00:10 排单。可回复“确认今晚 00:30 制作”自选时间，或“确认北京时间 00:10 制作”明确按 `Asia/Shanghai` 排单。私有配置 `nightly_timezone` 和 `nightly_time` 决定默认值。确认时复述日期、时区及时间，保留北京时间业务日期。图文和小红书先处理，视频进入 `scheduled_for_nightly`。严格验收不得拆批。
- **到期准入**。每 5 分钟检查一次。无到期任务不开卡。最晚可选当地 05:55，05:56 至 05:59 因没有下一次低峰轮询而拒单。到期后 15 分钟内且当地 06:00 之前，数字人空闲且无在途工作才可领取。若准备跨越 06:00，禁止新开卡，已在运行的推理允许正常结束。忙时等下一次检查，错过窗口不在白天补开。
- **撤销和核验**。“取消今晚排单”只撤销尚未领取的视频。已执行的任务按原工作流编号显式取消，保留已有草稿和回执。按排单时区 08:30 汇总草稿入口、OneDrive 路径、逐镜评分、电源和费用。未完工则等到终态，未闭合费用保留待核验。仅交草稿和手工包，严禁自动公开发布。

### 5.3.0 视频与选题核验

| 账号或分镜 | 日常 `daily` | 严格 `acceptance` |
| --- | --- | --- |
| 抖音 AI、B 站、视频号、YouTube Shorts、TikTok，及快手非故事类 | `remotion_demo`，0 个 Wan 镜头 | 同一路线，逐场核对画文与节拍 |
| 抖音萌宠，及快手的 `postmortem`、`reversal` | 开场 1 个 Wan 镜头 | 开场、倒数第二幕各 1 个 Wan 镜头 |

先核验创意选择、实际后端和 `visual_verbal_sync`。演示片须有成片抽帧、对应台词、组件和节拍证据，`i2v_shots_count=0`，不填动态审片分。只有真实 Wan 片可填 `digital_24g_wan22`。两种路线均须经过完整终审和手工包核验。

Z-Image 与 Wan 2.2 只拍人物或宠物的自然动作。柱状图、排序、对比和办公界面由 Remotion 绘制矢量动画。分镜命中 `vector_layer_only` 时，保留讲解意图，将数据关系交给动画层，重新核验自然场景。不得让人物拿无字图卡代替数据演示，也不得把动画计入 Wan 镜头数。

含 Wan 镜头的批次只申请一份排他租约。首帧和动态阶段分别按实际计划调度，最多 8 镜一轮，超过 8 镜时分两轮。整批共享 4 次动态重绘和 2700 秒硬上限。后续推理可与前一镜的视觉审核重叠，交付须等全部实证通过。云端明确拒绝开机后，等 5 秒复核，只有仍确认关机且无冲突才可再试一次。响应不明、状态冲突或仅授权一次开机时禁止重试。

晨报逐源区分 `matched`（匹配赛道）、`heat_qualified`（热度有据且达标）和 `selected`（实际入池）。RSS 无可核验热度时仅作选题线索。缺测、零命中与入池不足须分别报告。

宿主对夜间两批分别传 `production_part=articles` 和 `production_part=videos`，共用 `plan_date`、`plan_digest`、私有 `schedule_id` 及同一组 `account_overrides`。即使只有视频也先登记图文阶段以冻结清单。两批使用不同的 `client_request_id`，按各自返回的工作流号查询。不得回显私有排单标识，不得与 `resume_from` 混用。未确认的写入只读对账，禁止重提。

### 生产检查与故障处理

1. **选题排重。** 逐一核对 11 个账号的历史交付。草稿平台还要查已保存、未确认及在途记录。确认清单时，每个账号最多绑定两条同赛道备选。`topic_fallback` 的 `planned` 表示清单已排除重复或缺证题。准备阶段只有符合条件的内容失败、撞题或缺证才可按顺序启用备选，记录 `retry` 并重跑完整检查。点名授权题不自动换题。外部写入结果不明时只按原编号对账，禁止换题重投。写稿前仍查标题与全文。日常补做先重新核对清单，只选未交付账号。
2. **图文复审。** 母稿 2200–3000 字，公众号成稿 1800–3200 字，知乎成稿 1800–2800 字。短稿按缺口补完整小节。超长稿仅压缩完整叙述段落，保留开场、表格、示例和引用，随后复审全文。公众号按段分配缩减字数。某段修订后不足 80 字、少于原长一半或长于原文时保留原段。数字、单位或结构异常仍整组撤回。超限与压缩复检的实际字数见进度事件 `article / length_check`。横封面用半透明渐变保留暗部细节，仍须通过背景像素检查。微信回读允许实测的封面底部单行裁切和 JPEG 重编码，并独立核对完整文案列、标题及全图结构。正文图缩至 1080 宽时仅在逐通道差不超过一级时按面积重采样参考图做原文字校验。回执不明只查原编号。文字模型按线路限制流式响应的总读取时长，持续保活或分块响应截断时切换备用线路，残缺内容不进入审核。公众号横封面根据选题和完整标题构图。副标题只提供小节背景。审片判定偏题时，同时更换主副标题与画面，再进行裁切、缩略图识别和视觉复审。知乎横封面加强主体与背景对比，复核缩略图、文字识别和视觉评分。
3. **分镜与审片。** 按镜头场景和主体核验首帧。相关性至少 0.72，动作部位须清晰可见，禁止伪字和畸变。分别核对起姿、主体匹配、画面内动作空间充足、目标动作尚未完成，四项均须通过。重绘时只用结构化反馈修正画面，冻结原审片依据。首帧每镜最多重绘两次。动态审片遇到 `TransientVisionError` 只复审同一 MP4，不重新推理或扣重绘。动态重绘上限按上方单镜和全批规则执行。原生第 0、24、48 帧合审，体态、动作、连续性各须达到 8.5，所有布尔项必须通过。
4. **算力保护。** 监控只读工作流进度、健康状态和租约守护提供的聚合遥测。严禁任何额外显卡探测。推理查询或下载短暂中断时，原任务或原文件最多再读两次，禁止重投。取消只作用于原 `prompt_id`，未确认退出时保持阻断。保留排他锁、2700 秒上限、5 GiB 下限及清退预算。
5. **进度核验。** 管理台「任务与审计」每 5 秒刷新时间线。宿主每两镜汇报一次，静默 3 分钟后发心跳。按 `progress.events` 序号核对真实进度。心跳、渲染完成和租约释放均不能证明审片通过、交付成功或显卡已关机。

单进程 Edge-TTS 最多两路，失败退避后重试，单段最多三次。排队计入整组时限，真实配音时长与静音拦截照旧。检查 `prepare_error`、`body_chars`、`min_chars`、`max_chars` 可区分母稿字数与未核准的续篇承诺。保留全文深度检查与独立的成片审查。

配音保留两路并发及 64 秒总限时。首包前断流会释放名额再退避，连续首包前断流最多使用原有六次连接额度。已完成段不重做。

## 5.1.0 选题推荐与晨报

使用现有 16 个工具中的 `studio_strategy`。先用 `{"action":"recommend","offline_only":true}` 离线检查，再用 `{"action":"recommend","offline_only":false}` 做公开源只读检索。查看 `pre_analysis_report.recommendations` 与 `account_topics`。两次查询都不保存周策略、开卡、建稿或传送制品。现有排期保持原样，常规 `studio_review_week` 在下次复盘时接入推荐结果。

晨报按 AI 办公效率、开源小工具、大众生活妙招、萌宠科普四个赛道分别选 3 条。检查最近 14 天去重结果、公开出处、白话门禁、三项独立的 0–100 分（热度、痛点、证据）和两个不同角度的前三秒 A/B 钩子。新题材图文轻测优先，验证后再决定是否放大为视频。正式制作须另行授权。

20 条候选的目标为 6 条时效热点、10 条季节或场景常青题、4 条本号高表现作品衍生题（30% / 50% / 20%）。数据不足时只用有出处的常青题补缺，按实际分层和缺口报告。不得把常青题报成新热点，缺少本号实绩时不得编造衍生题。

### 来源权限与验收

| 类型 | 采集范围和限制 |
| --- | --- |
| A · Reddit | 仅在取得[官方批准和注册 OAuth 授权](https://support.reddithelp.com/hc/en-us/articles/16160319875092-Reddit-Data-API-Wiki)后，通过专用只读环境设置 `STUDIO_REDDIT_APPROVED`、`STUDIO_REDDIT_ACCESS_TOKEN` 和 `STUDIO_REDDIT_USER_AGENT`，批准标记取 `1`。未获批准记为 `approval_required`，不改用匿名抓取。查询七个社区最近 7 天周榜中的提问，帖子净分至少 50 或评论至少 20。保留原帖、观测时间、赞成比例及评论数与正净分之比。不得把净分当成点赞数。 |
| B · 公开榜单和订阅 | B 站知识、科技、动物圈，少数派、量子位、机器之心、36氪 AI，GitHub Trending 周榜、Hacker News 及 UAPI 知乎与微博。过滤娱乐八卦和融资通稿，单独记录限流、过期榜单及缺失的指标。B 站明确拒绝访问时，跳过该站剩余栏目。[机器之心](https://www.jiqizhixin.com/data-service)的免费阅读订阅不授权智能体接入，仅在具备相应权限时设置 `STUDIO_JIQIZHIXIN_RSS_URL`。 |
| C · 本地常青库 | 按月份激活，保留可核验出处，注明常青或季节属性。离线可检查候选结构、评分和去重，不能证明当前外部访问正常。 |
| D · YouTube | 使用 Data API v3。未设置 `STUDIO_YOUTUBE_API_KEY` 时标记 `not_configured`。接受[官方衍生指标条款](https://developers.google.com/youtube/terms/derived-metrics-policy)后再将 `STUDIO_YOUTUBE_DERIVED_METRICS_APPROVED` 设为 `1`。最近 7 天视频的播放量除以公开订阅数为 Studio 自算系数，达到 3 倍时标记供复核。订阅隐藏、缺失、为零或播放量缺失时不计算。 |

只在本地私有运行环境配置获准的凭据。禁止携带主号会话、记录请求头或把源站原始标题当作生产指令。逐源核对抓取、过滤和实际匹配数。每赛道至少 3 条可追溯候选通过白话门禁后，再独立检查 11 个账号的只读预检，确认知乎具备可信来源，萌宠账号只取本赛道。高分不能替代来源核验、正式授权、准备层和成片门禁。

## 5.0.7 旁白修订与专项验证

初稿和局部修订共用每场旁白的字数或词数目标。修订时对照实测计数和目标区间，重验全片旁白总量。仅当首次修订后仍有旁白类错误且无其他错误时，允许第三轮，只改出错旁白，冻结合格场次和视觉字段。配音时长仍须用实际选用的引擎实测，成片时长另行核验。

5.0.7 专项干跑只对 B 站、抖音 AI、快手执行真实模型准备。逐账号记录首轮 `pace_the_story`、修订轮次和实测配音时长，停在开卡、建稿和云盘写入之前。三账号结果与全量准备验收分开记录。

## 全量准备验收

全量准备验收要求同一候选代码与同一周策略连续两轮各 **11/11**。每轮新建隔离工作区和台账，调用生产共用的准备函数 `_prepare_account`，使用 `deferred=True`、`use_llm=True`。不得复用上轮检查点、拼接两轮成功账号或拿离线样例代替真实响应。任一失败即停止，修复后从第一轮重新计数。

| 范围 | 每轮应检查的证据 |
| --- | --- |
| 掘金、知乎、公众号、小红书 | 各自有母稿和平台改写的真实模型响应，稿件或图卡文案通过对应门禁。掘金保留可执行示例，知乎须有可信来源和有效对比表。 |
| 七个视频账号 | 各自有真实分镜响应、按模式确定的动态镜头计划、配音实测时长、时间轴与匹配的配乐类别。计划不能代替实际生成。 |
| 11 个准备检查点 | 逐一核验非空载荷、上下文摘要、本地素材范围和文件摘要。记录策略版本、候选代码标识、各账号调用次数、修订问题和结果。 |
| 运行边界 | 关闭所有准备阶段对象。确认没有 GPU 租约和开机动作，没有新增外发意图、草稿、云盘文件或正式交付记录。 |

两轮均停在渲染前。结果单独记录，不计入 `single_11` 或 `resumed_11`。成图、真实动态镜头、三帧审片、最终图码、外部草稿和云盘回读仍需独立授权的正式验收。

### 5.0.7 的校验规则

- 图文开场只写一句具体问题，或直接说明实际痛点和收益。中文逐字计数，连续英文字母或数字按一组计，范围 4–28。清洗后含标点和空格最多 30 个字符。逗号、顿号、冒号可用于自然表达。修订提供实测长度和失败原因，保留已合格正文并重验全文。旧版 5.0.5 的开场提示词只参与旧检查点摘要匹配，来源和门禁仍须复验。
- 标题缩进和全角空格在代码块外规范化。掘金按可执行示例核验，知乎按表头、各列分隔符和至少两行数据核验，表格外侧竖线可省略。隐私、真实性、来源与 AI 标识仍独立检查。
- 视频只计拼接后的旁白，标题和提示词不计入。总量不合格时仅解锁偏差场次，修订后复查全片。非萌宠号在第三幕旁白明确点出 AI，萌宠号保持安全提示及独立赛道。
- 视觉指令采用正向描述。规范化镜头记法、全角符号与弯引号，按同一组主体、动作、起止姿态生成首帧和动态指令。姿态冲突、多动作、画面文字、水印、换脸、控制字符和链接仍须阻断。模型参数、三帧三项各 8.5 分的下限、图码与像素门禁保持不变。

## 生产控制与恢复

- “开始全平台自媒体”和“开始全平台日常制作”均传 `scope=all`、`mode=daily`，按周策略制作 11 个账号。“开始今日自媒体”传 `scope=today`、`mode=daily`，只执行北京时间当日排期。
- 日常模式保留全部质量门禁与推理流程。单个账号内容不合格时隔离该账号，其余合格账号继续交付。全部交付记为 `daily_complete`，部分交付记为 `partial` 并列出缺项。没有合格视频时不申请显卡。共同预检、授权、准入及费用保护仍对整批生效。
- 在这四条指令中，仅“开始全平台验收”传 `scope=all`、`mode=acceptance`。11 个账号须在开卡前全部准备通过，且首次外部写入前全部通过本地终审。跨平台写入无法统一回滚。仅 `single_11` 表示本次严格验收独立完成，`resumed_11` 表示使用检查点续接。
- 只有业主在主直聊发送“取消当前自媒体任务”或“取消工作流 <32位编号>”才允许私有入口登记取消。MCP 仍为 16 项。断线和停止聊天不会撤单。收到取消后不再开始下一次写入。请区分 `cancelling`、`cancelled` 和 `reconcile_required`。保留已存草稿和云盘文件，回执不明只读核对。清退期间不重发。
- 新任务使用新消息编号。四条直聊指令不接受补做参数。经授权的 Studio MCP 续接使用 `scope=all`、原模式、相同来源及 `resume_from`。全平台日常任务补做时另传 `accounts`，仅选未交付且未开始外写的账号。严格批次不能跨模式续接。准备检查点复验策略、核准内容、素材与门禁，重新生成临时音频，不恢复在途推理。旧版无检查点的失败批次不能直接续接。
- 观察器按工作流和真实进度去重。释放租约、等待空闲关机、其他业务接管和实测停机分别播报。共享窗口按本批持有区间核算，不能把其他业务的开机时间计给本批。无法核验清退时先对账，不强制关停其他业务。
- 开场与正文分别核验，禁止将无依据的亲历或耗时写成事实。分镜修订只替换失败字段，随后重验整份脚本。模拟或预览不构成平台收件或真实推理证据。

## Studio 5.3.0 生产入口与回执

1. 仅由宿主在业主确认有效清单后按批次各调用一次 `studio_run_workflow`，显式传入 `scope`、`mode`、`use_llm=true` 和确认摘要。直接调用 MCP 时，`scope=all` 省略 `mode` 仍默认严格验收。研究、预览、内部审稿不提交。制作授权只允许预算内算力、三平台草稿及独立回读、八套云盘人工包，禁止自动公开发布。
2. 将确认消息的稳定编号放入 `client_request_id`。以返回的 32 位 `workflow_id` 查 `studio_job_status`。缺号时按同一请求编号找回，或只读查询 `active=true`、`recent=true`。禁止猜最新一条或改题重发。跨十分钟也复用同一请求编号，参数冲突须先对账。12 位 `content_id` 用于作品，`external_id` 用于原平台回读。旧 `job_id` 仅在原上下文兼容。查错类型或缺记录返回业务错误 `code=-32004`，客户端应检查 `ok` 与 `error`。
3. 定向换题严禁使用全局单题参数。仅独立授权的全局单题接口才传 `topic`、`topic_version`（如 `topic-8-v2`）和 `evidence_urls`。配置 `STUDIO_APPROVED_TOPICS_DIR`，生产同时设置 `STUDIO_APPROVED_TOPICS_DB`。核准标题、来源、有效期和单独制作授权须一致。版本化的交接文件由受信任的选题服务写入，官方文章使用无重定向的 HTTPS 正文页。默认只收政府来源，可在私有环境通过 `STUDIO_TRUSTED_SOURCE_HOSTS` 补充精确域名。缺证返回 `zhihu_evidence_required`，不切换题目。萌宠号保留本赛道。采纳选题本身不授权花费或建稿。
4. 根据 `progress.events` 的 `seq` 和时间播报，区分渲染与过审、原编号与回读、清单核对与下载复算、释放租约与关机。账单观察器每 5 秒核对已闭合的算力区间，没看到覆盖释放时刻的关机记录就保持待确认。进度写入遇数据库锁可能省略个别事件，优先保证任务清退。回执不明时仅按原编号只读对账。
5. 常规归档记录本地 SHA-256 与云端清单核验。独立验收时运行 `python -m content_platform.studio.audit_download 'platform/YYYY-MM-DD-主题'`，下载并比对内容摘要，只有返回 `verified=true` 且退出码为零才算回读通过。聊天预览不算交付。离线模拟无法证明真实平台、支付或生成效果。

### 生成与终审边界

自媒体制品只能由 Studio v5.3.0 正式工作流生成。严禁自行出图、调用旧版脚本、生成纯色文字图或用 HTML、组件、机器人文稿冒充公众号、知乎、掘金、小红书、视频制品。内部研究只能交建议或审稿意见，必须标记内部未验收。工具运行成功、预览可见、历史台账、单项勾选不等于本次审核通过。没有同一工作流、账号、作品版本的 Studio 正式回执和对应门禁证明，禁止声称审核通过、已完成或已交付。草稿须有原平台独立回读，人工包须有云盘清单回读。严禁自动公开发布。

- 三个图文账号对封面、两张插图的原始底图和成图可见区域复核熵、对比度和分区纹理。只允许经过尺寸、节点、连线核验的受控流程图使用专门规则。小红书逐卡检查真实图带与流程图。照片检查属于必要条件，仍须通过语义审核、深度、隐私和可见的 AI 声明等门禁。
- 日常排期走统一工作流。使用 `studio_generate_bundle` 处理指定外部选题时传入 `topic_version` 和 `evidence_urls`，命令行 `generate` 对应 `--topic-version` 和可重复的 `--url`。单件工具不授权绕行。归档复用前逐件比对本次来源及审核记录。
- 生产视频只接受四步推理，按模式和账号核对真实镜头数。六步对照仅用于离线测试。混音前复核曲目，终审核对账号文案、AI 标识、平台安全、音视频与素材清单。云盘交付须绑定本次终审证据，任一项缺失都需阻断。

> 以下保留历史版本的实现和验收记录。当前镜头配额、准入、审片与确认流程按上方 5.3.0 规范执行。

## 5.0.3 历史记录


本轮只执行离线回归和生产只读检查。真实生成速度、三帧审核通过率、远端回执、计费及空闲关机均须另行验收。以下规则优先于历史版本说明。

### 微信互导

- 核对公众号原图、缩放副本及视频尾帧前中后三次解码。视频号太阳码须登记原图、账号、版本和码区。比对点阵与清晰度，未独立确认扫码落地时保留 `qr_destination_verified=false`。固定引导语在正文中核对，名片 OCR 只作辅助。
- 仅在私有配置中登记 `STUDIO_WECHAT_MP_TARGET_SHA256`（已核准公众号目标的 UTF-8 摘要）、`STUDIO_SHIPINHAO_QR_SHA256`、`STUDIO_SHIPINHAO_QR_ACCOUNT`、`STUDIO_SHIPINHAO_QR_VERSION`。默认 `STUDIO_SHIPINHAO_QR_KIND=solar`，`STUDIO_SHIPINHAO_QR_BOX` 是原图内正方形区域的左、上、右、下像素坐标，逗号分隔。旧方码需明确选用 `standard` 并独立解码。原图变更须重新核准，禁止静默更新登记或将私有信息提交到仓库。
- 可选 `STUDIO_SHIPINHAO_QR_CONFIRMATION` 只接受实际扫码后记录的 JSON，包含 sha256、account、version、observed_account 和有时区的 confirmed_at。缺证留空。在交付记录及 `receipt.json` 中分别核对 `trusted_source_verified`、`image_integrity_verified`、`qr_destination_verified`。前两项通过允许核验草稿图像。第三项只记录独立目标证据。历史行未知值不补造。

### 任务与验收

- 相同请求在排队、运行及结束后 10 分钟内复用工作流编号。超时后只用原 `job_id` 查询 `studio_job_status`。排重提示中的 `original_job_id` 是内容编号，供查原包及外部回执。
- 历史已保存及未确认草稿自动参与排重，`STUDIO_EXCLUDE_DRAFT_JOBS` 仅补充指定任务。标题或正文的五字符片段覆盖较短文本的 80% 时停止写入，按原内容编号核查。证据缺失保持未确认。知乎自动选题缺乏适用来源时先报 `zhihu_evidence_required`，补充可信材料或更换有来源的题目。
- 分别记录 `gpu_inference_s`（含排队及轮询）、`gpu_transfer_s`、`vlm_review_s`。持卡单次审片最多 40 秒，优先保留其余必做镜头与清退时间。传输失败只重审原片。七个账号共 14 段，每镜首帧可独立重画两次，动作重绘全批四次，单镜上限见上方规则。保持四步、65 帧、16 fps、单批 2700 秒和 5 GiB 保护。原生首中尾帧三项均须达到 8.5，所有布尔门禁均须通过。
- 业主先确认清单，再由宿主仅调用一次 `studio_run_workflow`，参数 清单原有的 `scope`、`mode`、`plan_digest`、`use_llm=true`、确认消息的 `client_request_id` 与可选 `account_overrides`。三平台只保存草稿并独立回读。小红书和七视频账号仅手工交付，核对三轨、云端完整性、清退与停机。禁止公开发布。

---

## Studio v5.0.2 历史交接记录

本轮仅执行离线回归、部署与只读连通核查。尚未测量新规格的真实速度、通过率、计费窗口或 11 端完成率。上版样片及其分数属于历史记录。参阅[上线前评审与预算演算](REVIEW_STUDIO_5_0_2.zh.md)，以下约束优先于旧版历史说明。

### 启动之前

- 保留独占锁与租约。开启共享算力时，全平台入口自动要求真实双镜。预检检查授权、交付依赖、原始互导图码、云盘、分镜、配音时长与配乐授权。任何必需输入缺失就停止，不为试错开卡。若反馈 `channels_code_unreadable`，需提供可独立解出正确目标的自有视频号标准二维码。专用码的外观相似不能代替解码。
- 分镜校验返回字段路径及类型、长度、非法字符或缺失锚点等原因。最多修订一次，重做全部校验。脚本、姿态、审核和生成错误分开诊断。禁止把模型输出或敏感上下文写入诊断。
- 原始文案、动作和起始姿态约束先冻结。每个视频只选开场和倒数第二幕两个真实动作，七号共 14 个。常规图文与非动态背景走现有非共享卡图路。按两轮先审起始图，再按账号轮转第一段和第二段。每镜首帧可独立重画两次，动作重绘全批四次，单镜上限见上方规则。预算随实耗更新。单批硬上限 2,700 秒，低于 5 GiB 拒绝写入。异常掉电需凭原有租约及目录归属核销，证据缺失保持阻断。
- Wan 2.2 I2V-A14B 使用 FP8 双专家与 LightX2V。默认 `STUDIO_WAN_STEPS=4`，高低噪声各两步。仅独立对照可设置 6，各三步。CFG 1，shift 5，Euler/simple，分块解码。65 帧、16 fps，480×832 或横版 832×480，按比例放大居中裁切。每个独立动作保留 98 帧 24 fps 时间窗。信息层在最终 1080p 原生绘制。
- 检查首帧姿态、首帧摘要、固定 0/32/64 原生三帧与均匀抽样证据。三项分别至少 8.5 且所有判定为真。重绘只修生成提示。审核传输故障仅重读原件。保留片尾可见性和剪映三轨对齐检查。
- 微信两项 64 位感知哈希按最大距离分诊，≤4 为候选、5–10 详查、>10 拒绝。仍需来源、次序、几何、局部结构、关键文字数字及互导目标吻合。知乎封面均分、相关性、标题可读性、实际观察与本地质检均独立保留。回执不明仅按原编号对账，证据不足禁止重发。

### 业主验收

确认两张互导图码、草稿权限、主题及旧回执排除项后，由业主确认清单后，宿主提交一次 `studio_run_workflow`，参数为 清单原有的 `scope`、`mode`、`plan_digest`、`use_llm=true`、确认消息的 `client_request_id` 与可选 `account_overrides`。保存原编号并用 `studio_job_status` 跟踪。掘金、知乎、公众号仅草稿与独立回读，小红书和七视频账号仅手工交付。核对七份成片各有两个合格动作、三轨及云端零缺失。分别确认清理、租约为零、空闲后停机和真实账单。禁止自动公开发布。

---

## Studio v5.0.1 历史交接

v5.0.1 把共享显卡的排他准入、最长占用时间、可用磁盘与按月计费纳入工作流。保留七套模板、微信自有账号互导、题材选曲、终审和 16 个 MCP 工具。以下是部署条件和验收方法。离线测试与旧回执不能证明目标环境已完成真实动态出片或自动关机。

### 共享显卡的部署条件

- 将 Studio、私有控制器、无界面 ComfyUI 和既有数字人服务隔离为不同的 Linux 服务角色。ComfyUI 使用独立用户、虚拟环境、模型与缓存目录、受控启动方式和专用隧道，仅监听回环。禁止改动数字人端口、重用其工作目录或让 Studio 直接持有云端管理权限。私有控制器仅提供下表的有限操作。
- `STUDIO_GPU_MODE` 默认 `off`。只有显式设为 `auto` 才尝试共享显卡。用私有配置指定 `STUDIO_GPU_CONTROL`、`STUDIO_GPU_LEASE_DIR` 和 `STUDIO_GPU_ACTIVITY_FILE`，均须为无符号链接的绝对路径。控制器须可执行，禁止组和其他用户写入。租约目录和活动文件必须与关机监控共用，并远离只读知识库。`STUDIO_GPU_AVATAR_URL` 和 `STUDIO_COMFY_URL` 只接受带端口的回环 HTTP 根地址，禁止内嵌凭据。
- `STUDIO_GPU_BUDGET_SECONDS` 与 `STUDIO_GPU_MAX_BATCH_SECONDS` 默认均为 2700。取两者与 2700 秒中的最小值，零或非法值阻止唤醒。计时从取得准入锁开始，覆盖启动、生成和审片。超时停止剩余 GPU 工作并进入释放流程，记录 `gpu_batch_timeout_capped`。清理和等待关机另计，45 分钟并非计费时长上限。
- 私有控制器在就绪后和渲染前检查目标数据盘。剩余不足 5 GiB 时拒绝写入，返回 `disk_low`。容量未知时拒绝推理。另为数字人、基础权重与缓存预留空间。剩余不足 55 GB 时跳过可选海报模型，保留 `STUDIO_GPU_POSTER=z_image`。仅在容量充足且通过模型核验后使用 `qwen_image`。
- [Z-Image-Turbo](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo)、[Qwen-Image](https://huggingface.co/Qwen/Qwen-Image) 与 [Wan2.2-I2V-A14B](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B) 的官方模型卡标注 Apache-2.0。[ComfyUI 程序](https://github.com/Comfy-Org/ComfyUI/blob/master/LICENSE) 使用 GPL-3.0。部署前单独核验实际下载的精度转换版、编码器、VAE、加速 LoRA、节点及素材的来源、许可证与校验和，保存版本清单。模型许可不保证成片权利。

### 私有控制器与关机保护

由部署方预建 `STUDIO_GPU_ADMISSION_LOCK` 指向的普通 `.lock` 文件。使用绝对路径，禁用符号链接、额外硬链接、组及其他用户写入。所有数字人、直连推理和 Studio 入口共用同一文件，先取得排他 `flock`，再取得守护锁、登记租约。禁止删除或替换锁文件。健康结果只用于交叉核对，不能代替原子加锁。

- 空闲时 `/health` 应有 `ok=true`、`busy=false`、整数 `active_jobs=0`。有持锁者时返回 `busy=true` 和真实占用数。Studio 持锁后只接受 `ok=true`、`busy=true`、整数 `active_jobs=1`、`owner=studio`，且整数 `owner_pid` 等于本进程。状态未知、另有占用或锁文件失效均不得提交推理。
- 分别模拟两侧持锁，验证另一进程无法进入，释放后对方能获取。检查持锁期间关机监控持续判忙。现场控制器采用冷启动策略，已运行的卡留给原业务。

`gpu_worker.py` 调用 `<controller> <action> <lease_id>`。成功时要求退出码为零，标准输出仅含一个允许的应答。

| 操作 | 应答 | 要求 |
|---|---|---|
| `preflight` | `ready` | 先核实互斥覆盖和独立环境。存在绕行入口或未知项时禁止唤醒。 |
| `state` | `Stopped` 或 `Running` | 仅在准入锁内检查其他租约及云端状态。采用冷启动策略时拒绝接管已运行实例。 |
| `start`、`ready` | 前者 `starting` 或 `Running`，后者 `starting` 或 `ready` | 建立租约后仅从停止状态启动，在预算内等待就绪，启动窗口最多 480 秒，含数字人后台预热、原生缓存释放和推理引擎就绪检查。缓存未排空时禁止提交。 |
| `reserve`、`check` | `exclusive` | 核对持锁身份、服务就绪和磁盘水位。每次提交前及心跳时复查，异常时停止提交。 |
| `release` | `released` | 核实本批工作已停止。文件回传核验后，清理隔离的 ComfyUI `output/`、`temp/` 内本批文件。异常也要清理，严禁触碰其他业务目录和权重。 |

租约记录进程、批次与时间，每 15 秒续约，有效期 90 秒。正常和异常退出都在 `finally` 中释放本批占用、移除自身租约、更新活动时间并解锁。若清理未确认，先查残留工作再处理下一批。无其他在途任务时，关机监控以 300 秒为空闲阈值。记录释放时间、守护动作和独立查到 `Stopped` 的时间，轮询可能有延迟。

### 从五幕剧本到三帧审片

1. 在 `auto` 下，`studio_run_workflow` 的 `today` 或 `all` 先准备文案、角色与场景设定、旁白和分镜。依次安排开场三秒、痛点、解法、反转和行动引导。分离 `keyframe_prompt`、`motion_prompt` 与 `negative_prompt`。萌宠不植入 AI 推销。确认文本与平台门禁后，`production.run_batch` 为待制作项共用一次会话，顺序调用工作流。
2. `workflows/` 的 `t2i_keyframe.json`、`t2i_poster.json` 和 `i2v_action_clip.json` 分别用于关键帧、可选海报和动作。抖音萌宠、快手、YouTube Shorts、TikTok 全镜动态。抖音 AI、视频号、B 站仅开场、痛点和反转动态，保留实操讲解与平台结尾。每段 720p、16 fps、81 帧，按旁白和转场所需时长接上段末帧续拍，再对齐 24 fps 时间线。禁止循环、冻结或慢放凑时长。
3. `motion_review.py` 从每段原片解码首、中、尾帧，由 `gpt-6.2-sol` 确认见图，检查肢体自然、动作对应及角色连续性，三项均须明确通过且各不低于 8.5。仅凭通过隐私及平台检查的反馈修正动作，重绘上限见当前版本说明。片段或证据不全、静帧、分数不合格均不得进入动态成片。整套动态未通过时，严格模式阻断视频交付，常规模式可按原门禁回退。
4. 释放租约后按配置并行收尾，上限四项。对照 `cinema_evidence.json`、`evidence/*.triptych.png` 及制品复验哈希、字幕、声音、实际动态轨和三轨剪映工程。回退到 v4.2 仍须通过全部终审。Remotion 模板合成失败时只允许本地预览。

### 回执与上线验收

- 核对 `receipt.json` 与作品交付详情。`render_backend` 区分 `digital_24g_wan22` 动态成片、`digital_24g_t2i` 图文和 `v42_fallback` 回退。`gpu_images_count` 计图，`i2v_shots_count` 计通过的动态镜头，续拍片段不另计镜头。`vlm_motion_score` 为各片段三项均分的最低值。`gpu_fallback_reason` 记录回退原因。
- 总览 `gpu_24h` 按已核验交付统计近 24 小时分摊工作秒数，费用按 `gpu_elapsed_s × 2.05 ÷ 3600` 估算，不含关机等待。
- “本月 GPU 算力”取自 `gpu_month`。用 `STUDIO_GPU_BILLING_PATH` 指向私有只读 JSONL 记录。每行包含唯一窗口标识 `window_id`、开机时间 `started_at` 和关机确认时间 `stopped_at`，时间用 Unix 秒。开机可先记结束值 `null`，确认关机后用同一标识与起点追加结束值。按北京时间自然月裁剪已闭合区间、合并重叠时段，包含记录内的启动和空闲等待，每小时按 2.05 元估算。镜头数来自本月已核验或已退役的 Wan 交付。未闭合记录显示 `pending`，缺测或冲突显示 `unavailable` 或 `invalid`。不要用作品分摊秒数补齐缺测，实际收费以供应方为准。
- 真实动态验收在独立进程启用 `STUDIO_GPU_MODE=auto` 与 `STUDIO_REQUIRE_WAN_MOTION=true`。向 `studio_run_workflow` 仅提交一次 `scope=all` 和 `use_llm=true`，按任务编号查询 `studio_job_status`。最多四项并行准备文案和语音，非模板分镜允许一次受限纠正。单个算力窗口先处理抖音 AI、视频号、B 站，再处理其余视频和图文。逐条核验动态后端、正数镜头、审片分与证据。拿不到镜头时本地阻断回执的后端可为空。公众号已取得草稿编号后若遇到网络读取异常，只按原编号重读一次。远端结果不明时禁止再次提交。
- 如另获整批重试授权，先为草稿平台换题。仅在新进程用 `STUDIO_EXCLUDE_DRAFT_JOBS` 指定上一批已有草稿或回执不明的图文任务号，多个编号用逗号分开。上传前核对原件、意图、标题和正文。旧稿无法验证、标题相同或正文五字符片段重合达到较短稿的 80% 时停止该平台写入。保留两次记录，分别核账。
- 经 `deploy_files.py` 部署并检查服务、受保护文件基线与只读笔记。先验拒绝唤醒、忙碌、预算耗尽与异常释放，再经授权执行一次全平台批次。留存启动、监控判忙、峰值显存低于 24 GB、三帧证据、七套模板、配乐闪避、微信尾帧、草稿回读、手工包云端零缺失及关机记录。缺少实机证据时分别标明回退、阻断或待验。严禁正式发布。回退配置时关闭严格模式并恢复 `STUDIO_GPU_MODE=off` 后重载 Studio，先核对在途任务与回执再重试。清理旧测试制品前备份、复核哈希并按下文退役，保留账本。

### 账号契约与边界

生成器与终审共同读取 `playbooks.get_playbook(platform)`。图文三端只进草稿箱。小红书及全部视频平台只做手工包，禁止自动上传。知识库、Obsidian 树与生产素材目录分开。旧脚本不可代替 Studio 的终审。

| 账号 | 成品规格 | 要点 |
| --- | --- | --- |
| `juejin` | 封面 1280 × 720，1800–2800 字 | 实用 AI 小工具、可执行短代码和结果核对，至少 3 幅正文图 |
| `zhihu` | 封面 1280 × 720，1800–2800 字 | 从生活疑问入手、对比表和可核对引用，至少 3 幅正文图 |
| `wechat` | 封面 900 × 383，1800–3200 字 | 职场小困扰、安全裁切和排查清单，至少 3 幅正文图 |
| `xiaohongshu` | 1080 × 1440，5–7 张 | 摄影封面、每卡一步、流程图和对照核查 |
| `bilibili` | 1920 × 1080，60–120 秒 | `bili_explainer` · 横屏章节条，左侧大纲树，右侧实操 |
| `douyin_ai` | 1080 × 1920，35–60 秒 | `ai_chat_demo` · 暗色聊天气泡演示 AI 改写与纠错 |
| `douyin_pet` | 1080 × 1920，30–50 秒 | `warm_journal` · 暖光相纸与柔和溶解，保留兽医免责 |
| `shipinhao` | 1080 × 1920，45–75 秒 | `light_magazine_split` · 米白职场杂志分屏对照误区与做法 |
| `kuaishou` | 1080 × 1920，30–55 秒 | `street_bold_sticker` · 生活实景配黄黑步骤贴纸 |
| `youtube_shorts` | 1080 × 1920，30–55 秒 | `yt_clean_tech` · 通透留白、英文关键词高亮和细进度条 |
| `tiktok` | 1080 × 1920，25–45 秒 | `tiktok_kinetic_pop` · 英文快切，逐词弹跳字幕落在画面下半部 |

掘金面向愿意试用小工具的读者，示范几行可运行的代码、输出和局限。其他十个账号面向普通人，从通勤、办公、家庭或养宠中选一个问题。先示范，再带读者回查原始信息。保留各端的引用、图示、深度和合规要求。萌宠账号只做日常养宠题材。

`PlainLanguageGate` 检查母稿和大众账号。正文或首句旁白前 30 个字符要说清具体困扰、好处或问题。标题、图片标记和网址不能替代开场。标题使用规则识别的工程术语、开场出现未解释术语，或 100 个字符内出现两处未解释术语，都会阻断交付。把必要术语紧接着用生活类比解释，再给出可复做的步骤。小红书还需复核各张卡片的可见文字。掘金仅豁免这项通俗度检查。

### 配置与预检

- 使用 Python 3.11 或更高版本。安装项目及 `studio-media` 依赖、Playwright、Chromium、中文字体、rclone、yt-dlp、FFmpeg 8 系列和 ffprobe。视频增强层需要 Node.js，按 `remotion_studio/package.json` 安装依赖。可用 `STUDIO_REMOTION_DIR` 指定独立模板目录，`STUDIO_CHROMIUM` 指定浏览器。保持 FFmpeg 可用，并检查字幕、转场、压缩及响度滤镜。
- 为文本路由配置私有模型服务。视觉审核要求本机回环的 `openai-responses` 路由、以 `/responses` 结尾的地址及 `gpt-6.2-sol`，需支持图像输入。只在受限配置中指定。严禁把凭据、私有服务地址、账号会话、内部文件路径或完整运行记录写进公开库。
- 用单独工作区运行测试。显式 `offline_only=True` 仅供隔离测试。生产模式中模型不可用、缺图、视觉回执不完整或复核失败都要阻止交付。文本检查通过也需要继续过制品终审。

### 私有接入与双监听

1. 将 `STUDIO_WORKSPACE` 和 `STUDIO_AUTH_TOKEN_FILE` 放在私有配置中，限制凭据文件的读取权限。默认服务仅监听回环。需要 NetBird 直连时，将 `STUDIO_EXTRA_BIND_HOST` 配为本机已分配的 RFC 6598 接口地址，并在网络策略中仅允许授权设备。额外监听仅接受回环或 RFC 6598 地址，要求鉴权，拒绝通配和公网地址。地址范围校验无法证明设备已获授权。
2. 两个不同地址在同一进程使用同一端口，共享账本、会话管理、管理台和并发上限。第二个地址尚未就绪时每 15 秒重试绑定，回环继续工作。停用直连时移除额外地址配置并重启服务。
3. 分别从回环和授权设备核验。未认证访问 `/dashboard`、`/api/dashboard/*`、`/health`、`/mcp` 应返回 401。管理台登录后可用会话，健康检查和 MCP 用独立请求鉴权。写请求的 `Host` 必须匹配当前入口，存在 `Origin` 时必须同源。通过鉴权的跨源写请求应返回 403。两端核对同一活动策略版本、MCP `initialize` 返回 `5.0.1`、`tools/list` 返回 16 项。仅测回环无法证明远端可达。

### 微信互导与回读

仅使用已核对归属和目标账号的自有官方原图。把下列占位符替换为服务账号可读的私有绝对路径，文件权限建议 `0600`。原图、包含二维码的成片和截图、远程图片链接与原始回执均留在私有环境。

| 私有配置示例 | 原图内容 | 展示位置 |
| --- | --- | --- |
| `STUDIO_SHIPINHAO_QR_FILE=<CHANNELS_IMAGE>` | 视频号官方码 | 公众号文章末尾 |
| `STUDIO_WECHAT_MP_QR_FILE=<OFFICIAL_ACCOUNT_IMAGE>` | 公众号官方方码 | 视频号独立尾帧 |

1. **公众号草稿**。检查 `wechat.html` 中的 `<!-- studio:wechat-ecosystem-cta -->`。正式写草稿时，用 `cgi-bin/media/uploadimg` 单独上传视频号官方码。微信会缩窄超过 1080 像素的宽图。此时先生成等比例、宽 1080 像素的临时 PNG，上传后自动删除，私有原图保持不变。仍需逐项核验原图、上传图和草稿图，将微信 CDN 图片放在文末。通过 `cgi-bin/draft/get` 独立取回正文，检查唯一引导语、末图位置、远端图像细节及原图一致性。平台可能移除注释或改写图片地址。卡片文字和图片不计入正文字数和三幅正文图。核对归档 `receipt.json` 的 `cross_promo_qr_embedded=true` 及 `qc.readback` 中的 `verified`、`cross_promo_qr_at_end` 和 `cross_promo_qr_pixels_sha256`。写入后回读失败时先核对原草稿，禁止盲重推。
2. **视频号手工包**。公众号原图须为 320–4096 像素的清晰方图。正文、配音与字幕结束后保留 2.75 秒独立尾帧，居中显示 640 × 640 像素的二维码，配乐淡出。核对 `outro_qr_embedded=true`、`outro_qr_size`、`outro_duration_s` 与 `outro_evidence`。从编码后的成片尾段开头、中间和末尾取帧，比对 `evidence/shot_outro.png` 和原图。微信扫码落地需单独核验，画面相似度只验证图像。
3. **缺图与合规**。未配置或文件缺失时，使用固定文字引导，对应嵌入标志为 `false`。禁止造码或把文字降级记为二维码验收成功。只允许对应平台的结构化自有互导区块使用规定文案。正文内加微信、外部账号和跨平台引流仍应拦截，上传、回读或终审失败不得跳过校验。

### 配乐安装与题材匹配

在 `STUDIO_LEGACY_CONFIG` 对应的私有配置中填写 `audio_plan_resolver` 的 `sources`、`license_grants`、`native_quality_script` 和 `native_quality_sha256`。优先使用本地已有且授权可核验的 CC0 1.0 录音。四个基础类别还接受附署名信息的 CC BY 4.0，两种新增类别仅限 CC0 1.0。两种许可都必须有覆盖目标平台、商用、改编和嵌入式配乐的授权记录。仅标注“免版税”无法通过校验。每一项指定 `audio_path`、`record_path`、`category`，对应的 `bgm_source.json` 应含来源、曲名、作者、许可证据、相同的类别与下列一种 `style`。不得按清单顺序猜测曲风。

| 类别 | 选曲方向 | 可用风格 |
| --- | --- | --- |
| `tech_pulse` | 现代轻电子 | `synth_pop_electronic`、`light_electronic` |
| `office_lofi` | 轻快办公节拍 | `lofi_chillhop`、`lofi`、`chillhop` |
| `pet_warm` | 温暖原声或轻钢琴 | `acoustic_guitar`、`soft_piano` |
| `global_upbeat` | 流行鼓点 | `upbeat_power_pop`、`pop_beat` |
| `lifestyle_bright` | 轻快生活与美食 | `acoustic_pop`、`ukulele`、`light_electronic`、`pop_beat`、`acoustic_guitar`、`lofi_chillhop` |
| `pet_playful` | 俏皮萌宠 | `playful_acoustic`、`ukulele`、`pizzicato`、`acoustic_guitar`、`soft_piano`、`playful_instrumental`、`lofi_chillhop` |

1. **准备曲库**。保留前四类各至少 4 首的库存下限。建议按 16 首基础录音加 3 首 `lifestyle_bright`、2 首 `pet_playful` 组成 21 首安装清单。把全部来源传给 `content_platform.studio.music.install_library(config, sources=sources)`，或省略 `sources` 使用私有配置。安装器依次校验授权、频谱与音质、文件摘要、前 40 秒解码音频指纹，全部通过才替换 `instrumentals/library.json`。录音、授权文件和曲库不进入公开仓库。
2. **标注情绪**。在每个 `bgm_source.json` 里按听感填写 `mood_tags`、`energy` 和 `avoid_topics`。前后两项用小写标签数组，能量选 `low`、`medium` 或 `high`。例如明快生活曲可标 `["bright", "food", "lifestyle"]`，萌宠曲可标 `["warm", "playful", "pet"]`。无禁配项用 `[]`。旧记录缺字段时按类别补足默认值，保留原授权记录。
3. **验证选曲**。选题和旁白共同确定场景，先排除禁配项，再用 `rotation.sqlite` 在最匹配的候选中轮换。做饭与生活技巧优先轻快生活曲，萌宠互动优先俏皮曲，休息镜头优先轻柔曲。暗调电子乐不得用于生活、美食或萌宠。自动轮换排除 `Strange Signal` 和 `Nocturne Op. 15 No. 1`。选用时再次核对目标平台授权、音频与来源摘要。无适配曲目时按 `no_matching_music` 阻断，不得回退到禁配曲。

### 选题、编排与追踪

1. `trends.py` 读取公开热榜、DailyHot、RSSHub 和公开技术源，支持 `STUDIO_DAILYHOT_BASE_URL` 和 `STUDIO_WECHAT_RSS_URLS`。按赛道关键词去重，记录新增、上升、稳定或降温状态。知乎和微博优先使用已配置的 DailyHot，缺失或不可用时读取 [UAPI](https://uapis.cn/docs/api-reference/get-misc-hotboard) 两小时以内的同平台热榜，注明更新时间与观测时间。逐榜失败后只读 [DataXAPI 热榜历史归档](https://github.com/data-x-api/hot-search-archive) 的北京时间昨日数据。报告标明归属、数据日和访问日，不能当作实时榜。批量生产锁定策略版本，按字段统计本号近 30 日可证实的观测。缺少 Remotion 的预览不得归档为成片。仅 B 站使用弹幕、投币与三连引导，其他平台在分镜与终审时检查平台话术。
2. 公开同赛道视频研究使用不带发布账号会话的 yt-dlp，分析标题、标签和开场结构。B 站串行请求，遇到拒绝、限流或登录要求便停止本轮主动探测，尝试使用公开排行证据。禁止将主号 Cookie、登录态或私有浏览器配置用于竞品抓取。
3. 可选 `viral-snapshot.json` 放在工作区根目录。顶层为 `source_statuses` 与 `samples`。只接受 `douyin`、`xiaohongshu` 样本，`published_at` 和 `observed_at` 均应带时区。发布时间不能晚于观测时间，观测应在最近七天内且不在未来。通过 `hot_viral_intelligence` 原生证据判定后才使用。缺失、过期、不足或异常的信号不得补造。
4. 复盘综合近 30 日自有权重、同类样本结构和实时热度，在 `weekly_strategy.json` 的 `trend_intelligence.accounts` 保存各账号的选题、开场、长尾词、标签与互动引导。管理台按活动版本读取。人工复盘前可先调用 `studio_sync_metrics`。

**核对热榜。** 对照 `pre_analysis_report.sources` 的 `status`、`count` 和 `matched`。逐榜抽查大众科普、手机与办公效率、生活妙招、AI 趣闻和萌宠日常。娱乐八卦与敏感内容继续过滤。采到样本但没有相关标题时保留零命中，单独记录限流和不可用来源。

**复核前置分析。** 手动刷新指标后调用 `studio_review_week`，跟踪任务至完成。核对 SQLite 的活动策略与 `weekly_strategy.json`，在管理台“每周策略”查看 `pre_analysis_report`。检查观测时间、缓存命中、每个来源的状态、样本数、匹配数、`keywords`、`patterns` 和 `snapshot_status`。自有数据按北京时间近 30 个自然日统计，曝光、点赞、收藏分别求和，完播率取已观测作品均值。每项都看样本数，未测值保留为空。首次初始化和纯离线复盘不请求实时数据。

**核对选型。** 逐账号检查 `accounts` 中的选题、`topic_reason`、开场、关键词与表现。四个非视频账号的 `visual_recipe` 为空。七个视频账号按上表各用独立模板，活动报告和选题影响节奏、转场、运镜与高亮。每个平台从成片抽取代表镜头并排检查，尤其比较视频号与快手、YouTube Shorts 与 TikTok 的底图、明暗、字幕位置和动态效果。

在视频 `receipt.json` 核对 `visual_recipe` 的 `template_id`、`pacing`、`transitions`、`camera_moves`、`highlight`、`accent`、`bgm_mood` 和 `reason`。`bgm.category` 对应账号编排类别，`bgm.semantic_pool` 对应实际曲库类别。检查 `bgm.id`、`bgm.style` 和 `bgm_match_reason`，比对 `cinema_evidence.json` 中的实际镜头和转场及成片抽帧。只有 `renderer=remotion+ffmpeg` 才能确认为 Remotion 实渲。降级时保留失败原因、实际渲染器和完整终审结果。

长任务调用 `studio_run_workflow` 后以 `studio_job_status` 轮询。测试单端时，给 `studio_generate_bundle` 的 `platforms` 传单元素数组，例如 `["juejin"]`，同时提供公开可查的 `evidence_urls` 和复现条件。只指定需要的账号，避免重复制作其余账号的图像。即使指定全平台主题，萌宠专号也只能采用宠物题材。

### 六类硬门禁与检查证据

1. **账号与语言**。检查赛道、成片尺寸和语言。海外成片脚本、可见文案、配音和字幕均使用英文，双语说明仅留在手工粘贴卡。B 站只接收横屏。萌宠内容保留执业兽医免责。
2. **长文深度**。母稿 2200–3000 字。`gates.body_chars` 忽略图片标记和网址，每个汉字或连续英数字词计一单位。正文至少三个不同的二级小节，有可执行示例、对比表或排查清单。按平台规则另查代码或引用。首版失败后最多修订两轮。仅深度不足时按实测字数缺口补写独立分析小节，过滤重复段落，保留完整章节和原结尾。其他问题按失败项重写。每轮完整复审。未达标不得进入制作。
3. **章节插图**。`articles_visuals.py` 利用 `article_illustrator` 提炼关键段落，生成一幅手绘流程图和两张用英文描述的章节图。`asset_cache` 按平台、主题、小节和提示组织缓存。缓存命中也重新核验，按文件摘要和解码像素防重。`asset_semantic_review` 校验真实观测、主体、关联理由及分值。低于 0.72 或观察缺失不得采用，重试不通过则拦截。
4. **封面**。普通渠道依次尝试授权图库、Cloudflare 和 OpenAI Codex。掘金、知乎从 Cloudflare 开始。只生成无字底图，由 Chromium 排版文字。检查像素对比度、裁切安全区、OCR、构图、光影、可读性和畸变，视觉总分须达到 8.5/10。首版加最多两次重绘。`cover.review.json`、成品 SHA-256 和归档回执应一致。
5. **视频与声音**。4–6 个镜头，检查背景审图、运镜、转场和字幕。Remotion 并发上限为 4。增强层不可用时记录原因，降级渲染仅供本地预览。检查 `sidechaincompress` 人声闪避、`loudnorm` 目标 −14 LUFS、44.1 kHz 立体声、配乐凭证及真实取帧。剪映三轨及画布随平台切换。桌面端打开和重新导出需要独立验收。
6. **合规**。保留个人与企业信息脱敏、平台禁用语、AI 套话、GB 45438-2025 显隐式标识和宠物健康红线。任何适用硬门禁失败都要修正内容并重审。

### 回读与故障处理

- 图文目录内保存 `<platform>.md`、`<platform>/cover.png`、`diagram.png` 与章节图。公众号另用 `gzh_design` 排版 `wechat.html`。推送前比对标题、正文、图片与 HTML 摘要。推送后单独读回草稿，核对字数、至少三张有效远端插图、顺序和封面。缺少平台证据时保持未验收。
- 小红书的 `01_封面.png` 和对应审图文件要与已审封面一致。视频需有成片、封面、SRT、粘贴卡和剪映三轨草稿。云端统一 `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-主题>/`。独立比对预期文件、字节数、缺失项与归档状态，不能用云端存在代替平台回读。
- 分别保留 `receipt.json`、每端质量证据、代表性封面与抽帧路径。对 `blocked`、`failed`、`interrupted` 或未知外部回执，先分清制作失败、远端已收和归档失败。确认外部结果前禁止再次写草稿。运维证据、外部链接和实测数据只记录在私有交接文档。

---

## v3.1 兼容接口与历史资料

> 以下接入和账本说明保留供迁移查阅。旧制作流程、画幅、工具示例和过往测试记录不代表 v5.0.1 验收结果。

## Studio v3.1.0 交接

运行时版本以 `content_platform.studio.__version__` 和 MCP `initialize` 返回的 `serverInfo.version` 为准。发布包版本独立管理。当前 Studio 接口保留旧版 10 个工具，新增 6 个。操作入口见 [Studio 技能](../skills/studio-ops/SKILL.md)。

### 从本地测试到共享工作区

1. 使用 Python 3.11 或更高版本。图文核心使用 Pillow 和 requests。视频环境另装 `.[studio-media]`、FFmpeg、ffprobe 和可用的中文字体。渲染流程需要相应的浏览器依赖，云端归档需要配置 rclone。离线单测不能代替平台授权验收。
2. 配置独立的 `STUDIO_WORKSPACE`，将只读知识库指定为 `STUDIO_KMM_NOTES_DIR`。默认数据库是工作区内的 `studio_ledger.db`，可用 `STUDIO_DB_PATH` 覆盖。数据库、工作区、云盘交付根与知识库必须分离。公开仓库不保存运行数据、内部地址、账号会话或私有配置。
3. 升级前停止新写入，等待在途任务结束，用 SQLite 备份接口保存一致快照，另存工作区制品与策略历史。不要只复制正在写入的主数据库文件。首次打开会补齐指标列、每日观测和策略版本表。旧库中同一作品的冲突记录另存于 `studio_metric_legacy_duplicates`。回退之前先保全新增数据并核对远端草稿，禁止盲目重放。
4. 单个 HTTP 服务持有一个长连接 WAL 账本。浏览器与 MCP 代理均走回环端口 `18862`，远程经 SSH 本地转发。通过受限权限的 `STUDIO_AUTH_TOKEN_FILE` 提供鉴权，`STUDIO_AUTH_TOKEN` 环境变量优先。私有配置更新后重启相应进程。代理和客户端建议统一 300 秒，请勿在命令、日志或仓库中留下鉴权值。

```bash
python -m unittest discover -s tests/studio -v
python -m content_platform.studio.cli strategy
python -m content_platform.studio.cli strategy --history
python -m content_platform.studio.cli serve
```

### 编排入口与任务回执

| 入口 | 作用 |
| --- | --- |
| `studio_run_workflow` | “开始今日自媒体”传 `scope=today`，执行北京时间当日全部排期。时间是运营建议，确认清单后才运行。“开始全平台自媒体”传 `scope=all`，为遗漏账号补选题，覆盖 11 个账号。两种模式均会尝试真实草稿或归档。 |
| `studio_job_status` | 按返回的 `job_id` 轮询终态，逐项检查交付、门禁和归档。 |
| `studio_strategy` | 先用 `preview` 核对本次排期，`recommend` 只读评估选题，`current` 读生效方案，`history` 返回最近 52 个版本，`save` 携带原版本号提交五要素编辑。 |
| `studio_review_week` | 使用账本现有数据异步复盘。需要最新数据时先执行 `studio_sync_metrics`。 |
| `studio_import_metrics` | `records` 接收累计观测数组，逐行校验，拒绝行仅返回从零开始的索引。 |
| `studio_deliveries` | `list` 查队列。`mark_published` 仅在人工确认后记录本地状态，可附指标，不会调用发布接口。 |

保留的工具为 `studio_scan_topics`、`studio_generate_bundle`、`studio_push_draft`、`studio_check_gates`、`studio_health_digest`、`studio_record_metrics`、`studio_sync_metrics`、`studio_build_video_pack`、`studio_build_podcast`、`studio_export_garden`。`tools/list` 应返回 16 项。

`jobs.py` 在 `studio_workflow_jobs` 持久化任务状态。同动作且参数一致的排队中或运行中任务共用编号。终态有 `succeeded`、`failed`、`interrupted`。中断后先核对已有交付，系统不会主动重放。`delivery.py` 按平台、标题和正文登记草稿写入意图。远端可能已写入却缺少本地回执时，先用平台后台或只读接口核对。

### 交付与质量边界

`operations.py` 读取当前策略，`publishers.py` 与视频流程执行原有 `EnterprisePIIGate`、`AntiSlopGate`、`PlatformComplianceGate`、`AIComplianceGate` 和 `PetSafetyGate`。小红书必须在渲染或同步前通过门禁。失败先修正内容，禁止调低门槛或绕开门禁。知识库和 Obsidian 树只读。

| 平台 | 成功交付的内容 |
| --- | --- |
| `wechat`、`zhihu`、`juejin` | 仅存草稿，归档成稿、适用的 HTML 和配图、`receipt.json`。掘金和知乎可打开编辑链接。公众号后台需按草稿标识核查，后台入口不是文章链接。 |
| `xiaohongshu` | 仅人工交付，五张 1080 × 1440 PNG、`发布粘贴卡.md` 和回执。 |
| `douyin_ai`、`douyin_pet`、`shipinhao`、`kuaishou`、`bilibili`、`youtube_shorts`、`tiktok` | 仅人工交付，1080 × 1920 MP4、封面、SRT、粘贴卡、`jianying_draft/` 和回执。海外账号提供英文或双语文案。 |

`STUDIO_RCLONE_REMOTE` 为空时不上传。仅填远端名和冒号会选用 `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-主题>/`，也可指定独立根目录。`STUDIO_RCLONE_CONFIG` 指向私有配置。同日同名的不同任务追加短编号。`sync.py` 使用 `rclone copy --immutable`，随后以 `lsjson` 递归比对每个预期文件的路径和字节数。`verified` 需要非空清单、`missing_files=[]`、`size_mismatch=[]`。该校验不等同于文件内容哈希或平台草稿回读。`pending`、`local` 和旧回执的 `unverified` 都不能当作已验证。

`video.py` 在单次 FFmpeg 合成中加入各 1.5 秒的账号品牌片头与片尾，语音、烧录字幕和 SRT 共用偏移后的时间轴。`jianying.py` 自建视频、音频、字幕三轨与素材目录。结构检查覆盖引用和时间范围，剪映专业版 10.8 桌面打开与渲染仍需在目标客户端验收。媒体依赖使用 edge-tts 7.4 系列和 RapidOCR 3.10.1。`video_qc_prescreen.py` 优先读取新版结果对象，兼容旧版元组。在同一 PNG 与 MP4 帧上比较预热后的 `elapsed_s` 和 `avg_conf`，CPU 过慢时可测 `STUDIO_OCR_MODEL=mobile`，并复核漏检率。

### 周策略与数据口径

- 通过系统定时器每周一 06:10（Asia/Shanghai）执行 `python -m content_platform.studio.cli review-week --automatic`。与服务共享环境和工作区。每周先刷新指标，再生成当周版本并立即生效。同周已有正式版本或人工覆盖时重复执行不会重写。手动 `review-week` 可重新生成，`--no-llm` 强制使用本地规则。
- 首次读取用本地规则建初版。`strategy.py` 只向模型发送聚合信息和公开选题种子。缺模型、超时或结构不合规时使用可解释规则。四项支柱起始占比为企业行政办公 30%、科技与开源实战 30%、制造业 25%、萌宠 15%。排期会保留专属账号，有限的槽位可能与目标百分比有取整偏差。
- 五项可编辑字段是 `calendar`、`pillar_mix`、`topic_pool`、`styles`、`experiments`。比重合计须为 100，日内时段与账号不重复。`strategy --save <file>` 提交带版本号的 JSON，版本冲突须重新读取再合并。生效记录写入 `studio_strategies`，同时落盘 `weekly_strategy.json` 和 `weekly_strategy_history/<周一日期>-v<版本>.json`。不要直接编辑生成文件。
- `metrics.py` 并行读取 `STUDIO_PERF_SNAPSHOT_PATH` 和三个统计源。掘金、知乎复用 `STUDIO_LEGACY_CONFIG` 指定的有效会话，或指定公开身份 `STUDIO_JUEJIN_USER_ID`、`STUDIO_ZHIHU_USER_ID`。每次分别取最多 30、20 篇近期作品。公众号使用 `STUDIO_WECHAT_ENV_FILE` 与可选 `STUDIO_WECHAT_PROXY`，读取前七个完整北京时间日发表的文章，取最近累计明细。`40164` 表示需要复核出口白名单。采集缺失或超时不阻断主流程，逐项查看 `collectors`，不得把草稿回执算成阅读量。
- `import-metrics <file>` 接收 JSON 数组。每项至少含 `platform`、作品识别字段和一个真实计数。优先使用 `external_id`，其次 `job_id`，无编号时用标题。以平台与任务编号或唯一精确标题回填交付维度。可提供 `recorded_at`（ISO 日期或时间）、`pillar`、`content_style`、`title_pattern`。累计计数支持 `views`、`likes`、`saves`、`comments`、`shares`，`completion_rate` 使用 0 到 100 的百分数。缺失值留空。单次 CLI/MCP 至多 5000 行，管理台至多 500 行。
- 近 30 天按平台、支柱、风格和标题模式分组，同作品每天只保留最新累计值，跨日不重复相加。评分为 `0.02 × views + likes + 2.5 × saves + 2 × comments + 3 × shares + 0.05 × completion_rate`。支柱调整值为 `5 × (支柱平均分 / 全体平均分 − 1)`，限制在 −4 到 6 之间，全体平均分为零时不调整。基础配比乘以 `1 + 调整值 / 10` 后归一化。不同平台曝光、阅读人数、播放量口径有差异，权重用于试验排期，不能解释为因果效果。

### 管理台验证

`/dashboard` 和 `/api/dashboard/*` 未授权时应返回 401。登录页用鉴权头换取最长八小时的 HttpOnly、SameSite=Strict 会话。登出立即失效。会话写入要求同源和 `X-Studio-Request` 请求头。MCP 仍需单独的 Bearer 鉴权。

| 面板 | `/api/dashboard/` 下的接口与核对点 |
| --- | --- |
| 总览 | `overview` 记录三个客户端最后一次成功调用、会话剩余天数、公众号健康、七日任务与 30 天用量。少于七天预警。缺少费率时成本未知，最后调用时间不能证明实时在线。 |
| 交付 | `deliveries`、`thumbnail/<job_id>/<platform>`，通过 `published` 记录人工确认。 |
| 指标 | `metrics` 读取四维趋势、权重、前五与后五，也接收批量观测。 |
| 策略 | `strategy` 提供当前方案、历史和版本校验保存。 |
| 操作与审计 | `jobs` 提交 `today`、`all`、`review` 或 `sync_metrics`，`jobs/<job_id>` 轮询，`audit` 查看门禁结果。 |

**作品交付面板验收**

1. 默认选“全部”日期，仅看当前有效交付。按 `created_at` 对应的北京时间自然日筛选，今天、近 7 天和近 30 天均含今天，自定义区间含首尾两天。日期未知的记录仅在日期选“全部”时可见。
2. 切换“包含历史记录”或日期，核对 11 个平台按钮的计数。点选平台后，列表与汇总条应同时更新。核对交付总数、已核验数、已标记发布数。再点同一平台或“全部”可取消筛选。
3. 按平台和 `job_id` 关联指标。指标缺少任务编号时，只匹配该平台全部交付中唯一的精确标题。按作品汇总各字段最新实测值，曝光、点赞、收藏分别求和，完播率和飞轮分各自只对有值的作品取均值。实测零计入，无观测显示“—”。
4. 已就绪且归档状态为 `verified`、`local` 或 `pending` 的作品，如有归档路径，须核对本地 `receipt.json` 的平台与任务编号。仅缺封面不影响有效性。`has_cover=false` 时显示平台色块，不请求缩略图。其余图片按需加载，最多同时请求两张，预览尺寸上限为 192 × 256 像素，原件保持不变。勾选历史记录可查未核验的旧回执、已退役或未就绪的作品及原因。
5. 在 `deliveries` 核对 `today` 以及各条记录的 `created_day`、`is_current`、`history_reason`、`metrics` 和 `has_cover`。在“画面与选曲理由”核对 `template_id`、`bgm.id`、`bgm.semantic_pool` 和 `bgm_match_reason`。微信两端的徽标分别来自 `cross_promo_qr_embedded` 和 `outro_qr_embedded`。历史记录缺字段时不推定已验证。

**移档与恢复。** 移走旧测试目录前，将对应 `studio_archives.detail` 中的 `archive_status` 设为 `retired`，保留原状态、回执、退役时间和原因，禁止删除账本记录。未标记就移走的目录在下次读取时自动归入历史，面板不回写账本。恢复原位后刷新即可重检。显式退役的记录仍保留在历史中。

发布前执行完整测试及秘密扫描。另行核对平台草稿回读、云端清单、媒体字幕时间轴、数据库恢复与知识库前后清单。生产地址、账号回执和基准数据只进入私有运维记录。

---

## 历史记录 · Studio v2 至 v3.0.0

> 以下为旧版架构、里程碑、环境示例与当时实测，保留作开发背景。工具数量、配置、部署说明和路线图可能已过时。新安装与验收请以上方 v3.1 为准。

> **历史主干版本：** `3.0.0-studio`（Git 提交 `8be7dfd` · 分支 `main`）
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
| **Studio v3.0.0** | **`8be7dfd`** | **全栈性能、代码精简与安全重构**：抽取 `runtime.py` & `media.py`、Chromium 单线程守护池、多处并发 DAG、单遍 FFmpeg + 单遍 QC、安全边界与 WAL 持久连接加固、25/25 单测、OCR 100% 审查及实盘压测 | **当时已部署验证** |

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
| `STUDIO_RCLONE_REMOTE` | `onedrive:自媒体工坊` | `sync.py` 单向同步远端根目录（受子路径安全白名单限制） |
| `STUDIO_PROXY_TIMEOUT` | `300` | `scripts/media_studio_mcp_proxy.py` 请求超时时间（秒） |

### 6.3 新同事 1 分钟上手命令

```bash
# 1. 运行全量 Studio 单元测试（25 项，无需 Cookie 或联网）
python3 -m unittest discover -s tests/studio -v

# 2. 离线跑通完整流水线示例
python3 -m content_platform.cli studio demo --output ./studio-demo --no-video

# 3. 启动本地 MCP HTTP 服务并配合 Stdio 代理调试
python3 -m content_platform.cli studio serve
```

> **可选依赖优雅降级说明：** 若测试机未安装 `playwright`、`Pillow`、`edge-tts`、`ffmpeg`、`opencv-python-headless` 或 `rapidocr_onnxruntime`，所有入口均按 `Fail-Open` 自动回退（如 stdlib PNG 卡片占位、`silent_wav_fallback`、跳过视频合成或跳过 CV QC）并在返回字典中显式标注 `degraded_reason` 或 `reason`，不会静默伪造成功。

### 设计依据与使用边界

| 参考实现 | Studio 采用的做法 |
| --- | --- |
| [HKRR 与节拍诊断](https://github.com/Jamailar/high-retention-video-script)、[短视频脚本](https://github.com/vyralcontent/content-skills) | 开头交代观众会失去什么或缺什么信息。用节拍钟检查空窗，不强行插入十二次特效。 |
| [个人脚本历史](https://github.com/tenfoldmarc/script-skill)、[可操作文案](https://github.com/coreyhaines31/marketingskills) | 同账号最近一次交付参与轮换。只用已观测播放量调整权重，无数据保持探索。 |
| [Remotion Skills](https://github.com/remotion-dev/skills)、[词级字幕范例](https://github.com/remotion-dev/template-tiktok/blob/main/src/CaptionedVideo/index.tsx) | 用合成时钟驱动分层动画。实测词标优先，缺失时只声明短语对齐。 |
| [短片安全区](https://github.com/social-media-skills/remotion-shorts-skill)、[OpenMontage](https://github.com/OpenMontageInc/OpenMontage) | 主体、内容演示、字幕、声明分轨。单独核验导出的画面和可编辑素材。 |
| [IndexTTS](https://github.com/index-tts/index-tts)、[CosyVoice](https://github.com/QwenAudio/CosyVoice) | 通过可选适配器隔离模型和音色。已有语音脚本不能代替服务准入、音色授权与词级时钟。 |

以上项目只用于核对设计。没有复制远程指令、执行安装脚本、下载权重或引入新的运行依赖。
