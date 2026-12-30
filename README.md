# AI Self-Media Tools

[English](README.en.md) | 当前版本 `5.3.1` | [连续开发与交接文档（中文）](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md) · [Continuous Dev (EN)](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md)

Studio v5.3.1 为 11 个账号分别生成图文或视频。通过 MCP 和私有管理台查看选题、执行排期、审核内容并核对交付。工作区使用 SQLite 记录策略版本、任务和回执。

## 5.3.1 先核对口播和画面，再分配算力

### 账号路线与交付证据

- 先选题、原型与算力路线，再请求生产模型。图文四个账号共享创意轮换和反套话检查，同时保留各自的专业审核与草稿排重。日常模式隔离单账号故障，公共存储、执行权与全局安全异常仍阻断整批。严格验收必须全部通过。
- 知识演示只编排内容。可选的授权主播另标自然语句区间。情景镜头必须绑定主体、情绪、环境原因与实际台词，开卡前至多做一次局部因果修订。无关背景不得充当论据。
- 每场用有序数据驱动来源关系、操作步骤、前后对照、参数数值、输入输出、条件分支或观察响应。演示写独立检验方法，假设须明说，外部事实需有核准来源和对应原文。不能用口播证明自身。开头三秒有具体价值，收尾给出实用行动，保留账号专属互动要求。
- 核对正式 MP4、工程内无口播字幕的动态视频、人声、配乐、音效和可编辑字幕。查验 `draft_roundtrip` 的时间线重编码与关键帧对照证据。若未在剪映客户端重新导出，必须另列这项验证边界。


知识讲解优先用 Remotion 展示步骤、口令、对比与出处。逐场核对 `headline`（屏幕标题）、`narration`（带标点的完整口播）与 `anchor`（原句中的连续短语）。SRT 和配音只取口播。开头 3 秒点明后果、反差或缺失信息，拒绝标题硬拼、重复段落、空泛教程腔和无效道别。画面与信息必须持续推进，间隔不得超过 3.5 秒。

用 `studio_strategy` 的 `recommend` 查看 `pre_analysis_report.creative_pools`。每个账号从 6 种叙事原型和 8 种开场角度中选取组合。14 天内排除上次已核验交付的原型。只有能关联到本号作品的近期实测播放量才影响开场权重，无数据时等权。检查点和交付证据须保留 `retention`。

配音默认走 Edge-TTS。检查长停顿处理、词级或短语级字幕、转场音效和 −14 LUFS 成片响度。高表现力人声与数字人均需独立授权及可用适配。数字人忙、未配置或超时时保留纯演示。按[配音与主播接入说明](docs/STUDIO_VOICE_BRIDGE.zh.md)核实实际引擎与主播状态，不能把模拟结果报成真人实测。

### 仅适用于 Wan 镜头的制作要求

机位由导演统一为平视。分镜写清主体、起姿、一个动作和终态。极端机位在渲染前拦截。姿态未过时，查看首帧回执的 `pose_reason`。两次重绘按子因逐次纠偏，核对各次 `prompt_sha256` 不同、`brief_sha256` 一致。

新生产的 `motion.prop_id` 标识人物 `person` 或宠物 `pet`。明确主体、当句痛点带来的情绪和可见的环境原因。禁止用无关转头填充背景。每镜只做一个清晰动作，不要求手部或道具位移。旧版推、举道具的分镜指令不可用于新生产。口播负责讲解，图表、文字与软件界面由 Remotion 叠加。

Wan 每镜原生 49 帧，16 fps，时长 3.0625 秒。第 0 帧核对起姿。仅 `person` 和 `pet` 允许动作自然减速收尾，肩膀可随主体自然转动。第 24 帧须明显向目标推进或已基本到位，旧版物体镜头仍须显示明确的中间位移。第 48 帧须在目标姿态稳住。另从第 0 帧起每隔 6 帧均匀取样，共 9 帧。合成后复核转场未遮住动作尾帧。动作方向错误、回摆、闪烁、畸变、漂移或仅靠运镜制造位移均拒绝。三帧无法证明帧间从未回摆。体态、动作、连续性各须达到 8.5，所有布尔项均须通过。

日常批次仅有一个真人转头动态镜头时，先生成一次，未通过时最多定向重绘三次。双眼在末帧须稳定直视镜头。只修正生成提示，所有轮次沿用原始审片目标。其他动态镜头与首帧各最多重绘两次。动态重绘仍受全批四次上限和剩余时间限制，通过即停。

预算按整段开机窗口核对。先从总时长留出释放租约后等待关机的时间。租约内只预留一次清退时间，取租约时长的 20% 与 60 秒中的较小值。重绘准入、推理、审片与清退线程共用同一工作截止时间。不得把释放租约当成已经关机。

## 5.3.1 先看选题，再确认制作

1. 业主在 Magic 主直聊发送“开始全平台自媒体”或“开始今日自媒体”。入口只用 `studio_strategy` 的 `action=preview` 读取周策略、北京时间排期和可用备选。核对每个账号的标题、分层和来源。无分层记录时标为周策略未分层。此时未开卡、未建稿、未入队。
2. 对当前清单可回复“确认开始制作”，或“把公众号和知乎换成选题 #8，其余确认开始制作”。后者只替换两个账号，要求该版本已获正式制作授权且官网材料核验通过。研究卡、备选标题和确认消息本身不能代替来源与授权。缺证、授权过期、账号不在排期或涉及萌宠替换时拒绝该请求，不自动改用原题。
3. 清单限 30 分钟且不跨北京时间日期。新清单替代旧清单，确认后不得重复使用。原生入口把 `plan_digest` 和可选 `account_overrides` 传给原有工具，服务端按账号读取核准版本并核对实际排期。确认后必须收到 32 位工作流号才可称已启动。聊天断线不会取消在途制作。
4. 本人主直聊“授权选题 #8 正式制作”只核验已批准且有官方依据的卡片并登记授权，不启动制作。需重新索取清单后再确认。裸标题与口头确认不能补齐缺失证据。

### 立即制作或夜间制作

- **立即制作**。本人主直聊回复“确认开始制作”“好的，确认开始制作”“可以，开始制作”或“立即开始制作”。一次可指定多个不同选题，例如“把公众号和知乎换成选题 #8，掘金换成选题 #9，其余确认开始制作”。同一账号不能重复指定。逐题核对版本、官方来源与制作授权，萌宠账号独立。否定句、群聊、转发和引用均无效。
- **日常排单**。默认北京时间（`Asia/Shanghai`）00:10。清单按实际算力分组。“确认今晚制作”立即处理图文和零 GPU 视频，只排需要 GPU 的账号。“确认今晚全部制作”全部等待到点。“确认今晚 00:30 制作”可调时间，“确认洛杉矶时间 00:10 制作”指定 `America/Los_Angeles`。保留北京时间业务日，核对换题后的分组。严格验收不得拆单。
- **到期准入**。每 5 分钟轮询一次，按指定时区接受 18:00 至次日 04:55 的有效时刻。默认领取窗口从 00:10 到 05:00 前。零 GPU 阶段独立执行。仅需卡任务礼让数字人，开机前复核预算、预计时长和 06:00 安全边界。过期不得转白天开卡。
- **撤销和核验**。“取消今晚排单”只撤销尚未领取的部分。已执行的任务按原工作流编号显式取消，保留已有草稿和回执。按排单时区 08:30 汇总草稿入口、OneDrive 路径、逐镜评分、电源和费用。未完工则等到终态，未闭合费用保留待核验。仅交草稿和手工包，严禁自动公开发布。

### 5.3.1 视频与选题核验

| 账号或分镜 | 日常 `daily` | 严格 `acceptance` |
| --- | --- | --- |
| 抖音 AI、B 站、视频号、YouTube Shorts、TikTok，及快手非故事类 | `remotion_demo`，0 个 Wan 镜头 | 同一路线，逐场核对画文与节拍 |
| 抖音萌宠，及快手的 `postmortem`、`reversal` | 开场 1 个 Wan 镜头 | 开场、倒数第二幕各 1 个 Wan 镜头 |

先核验创意选择、实际后端和 `visual_verbal_sync`。演示片须有成片抽帧、对应台词、组件和节拍证据，`i2v_shots_count=0`，不填动态审片分。只有真实 Wan 片可填 `digital_24g_wan22`。两种路线均须经过完整终审和手工包核验。

Z-Image 与 Wan 2.2 只拍人物或宠物的自然动作。柱状图、排序、对比和办公界面由 Remotion 绘制矢量动画。分镜命中 `vector_layer_only` 时，保留讲解意图，将数据关系交给动画层，重新核验自然场景。不得让人物拿无字图卡代替数据演示，也不得把动画计入 Wan 镜头数。

含 Wan 镜头的批次只申请一份排他租约。首帧和动态阶段分别按实际计划调度，最多 8 镜一轮，超过 8 镜时分两轮。整批共享 4 次动态重绘和 2700 秒硬上限。后续推理可与前一镜的视觉审核重叠，交付须等全部实证通过。云端明确拒绝开机后，等 5 秒复核，只有仍确认关机且无冲突才可再试一次。响应不明、状态冲突或仅授权一次开机时禁止重试。

晨报逐源区分 `matched`（匹配赛道）、`heat_qualified`（热度有据且达标）和 `selected`（实际入池）。RSS 无可核验热度时仅作选题线索。缺测、零命中与入池不足须分别报告。

### 生产检查与故障处理

1. **选题排重。** 逐一核对 11 个账号的历史交付。草稿平台还要查已保存、未确认及在途记录。确认清单时，每个账号最多绑定两条同赛道备选。`topic_fallback` 的 `planned` 表示清单已排除重复或缺证题。准备阶段只有符合条件的内容失败、撞题或缺证才可按顺序启用备选，记录 `retry` 并重跑完整检查。点名授权题不自动换题。外部写入结果不明时只按原编号对账，禁止换题重投。写稿前仍查标题与全文。日常补做先重新核对清单，只选未交付账号。
2. **图文复审。** 母稿 2200–3000 字，公众号成稿 1800–3200 字，知乎成稿 1800–2800 字。短稿按缺口补完整小节。超长稿仅压缩完整叙述段落，保留开场、表格、示例和引用，随后复审全文。知乎横封面加强主体与背景对比，复核缩略图、文字识别和视觉评分。
3. **分镜与审片。** 按镜头场景和主体核验首帧。相关性至少 0.72，动作部位须清晰可见，禁止伪字和畸变。分别核对起姿、主体匹配、画面内动作空间充足、目标动作尚未完成，四项均须通过。重绘时只用结构化反馈修正画面，冻结原审片依据。首帧每镜最多重绘两次。动态审片遇到 `TransientVisionError` 只复审同一 MP4，不重新推理或扣重绘。动态重绘上限按上方单镜和全批规则执行。原生第 0、24、48 帧合审，体态、动作、连续性各须达到 8.5，所有布尔项必须通过。
4. **算力保护。** 监控只读工作流进度、健康状态和租约守护提供的聚合遥测。严禁任何额外显卡探测。推理查询或下载短暂中断时，原任务或原文件最多再读两次，禁止重投。取消只作用于原 `prompt_id`，未确认退出时保持阻断。保留排他锁、2700 秒上限、5 GiB 下限及清退预算。
5. **进度核验。** 管理台「任务与审计」每 5 秒刷新时间线。宿主每两镜汇报一次，静默 3 分钟后发心跳。按 `progress.events` 序号核对真实进度。心跳、渲染完成和租约释放均不能证明审片通过、交付成功或显卡已关机。

单进程 Edge-TTS 最多两路，失败退避后重试，单段最多三次。排队计入整组时限，真实配音时长与静音拦截照旧。检查 `prepare_error`、`body_chars`、`min_chars`、`max_chars` 可区分母稿字数与未核准的续篇承诺。保留全文深度检查与独立的成片审查。

## 5.1.0 选题推荐与晨报

使用现有 16 个工具中的 `studio_strategy`。先用 `{"action":"recommend","offline_only":true}` 离线检查，再用 `{"action":"recommend","offline_only":false}` 做公开源只读检索。查看 `pre_analysis_report.recommendations` 与 `account_topics`。两次查询都不保存周策略、开卡、建稿或传送制品。现有排期保持原样，常规 `studio_review_week` 在下次复盘时接入推荐结果。

晨报按 AI 办公效率、开源小工具、大众生活妙招、萌宠科普四个赛道分别选 3 条。检查最近 14 天去重结果、公开出处、白话门禁、三项独立的 0–100 分（热度、痛点、证据）和两个不同角度的前三秒 A/B 钩子。新题材图文轻测优先，验证后再决定是否放大为视频。正式制作须另行授权。

20 条候选的目标为 6 条时效热点、10 条季节或场景常青题、4 条本号高表现作品衍生题（30% / 50% / 20%）。数据不足时只用有出处的常青题补缺，按实际分层和缺口报告。不得把常青题报成新热点，缺少本号实绩时不得编造衍生题。

[检索配置、公开源授权与验收步骤](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md#来源权限与验收)

## 5.0.7 旁白修订与专项验证

初稿和局部修订共用每场旁白的字数或词数目标。修订时对照实测计数和目标区间，重验全片旁白总量。仅当首次修订后仍有旁白类错误且无其他错误时，允许第三轮，只改出错旁白，冻结合格场次和视觉字段。配音时长仍须用实际选用的引擎实测，成片时长另行核验。

5.0.7 专项干跑只对 B 站、抖音 AI、快手执行真实模型准备。逐账号记录首轮 `pace_the_story`、修订轮次和实测配音时长，停在开卡、建稿和云盘写入之前。三账号结果与全量准备验收分开记录。

## 全量准备验收

同一候选版本和周策略须在独立工作区连续完成两轮真实准备，每轮 **11/11**。四个图文账号核验母稿、平台稿或图卡文案。七个视频账号核验分镜、实测配音时长和配乐类别。每轮都要使用真实模型响应，逐账号复验准备检查点。任一账号失败即停止，修复后重新累计两轮。

图文首句按正文计数为 4–28 字，清洗后最多 30 个字符，允许逗号、顿号、冒号和明确的痛点或收益。视频按实际旁白核算总量，主体和起姿由结构化分镜确定。准备验收止于开卡前，不生成成片、不建稿、不上传、不发布。两轮结果须另附实测记录。

## 生产控制与恢复

- “开始全平台自媒体”和“开始全平台日常制作”均传 `scope=all`、`mode=daily`，按周策略制作 11 个账号。“开始今日自媒体”传 `scope=today`、`mode=daily`，只执行北京时间当日排期。
- 日常模式保留全部质量门禁与推理流程。单个账号内容不合格时隔离该账号，其余合格账号继续交付。全部交付记为 `daily_complete`，部分交付记为 `partial` 并列出缺项。没有合格视频时不申请显卡。共同预检、授权、准入及费用保护仍对整批生效。
- 在这四条指令中，仅“开始全平台验收”传 `scope=all`、`mode=acceptance`。11 个账号须在开卡前全部准备通过，且首次外部写入前全部通过本地终审。跨平台写入无法统一回滚。仅 `single_11` 表示本次严格验收独立完成，`resumed_11` 表示使用检查点续接。
- 只有业主在主直聊发送“取消当前自媒体任务”或“取消工作流 <32位编号>”才允许私有入口登记取消。MCP 仍为 16 项。断线和停止聊天不会撤单。收到取消后不再开始下一次写入。请区分 `cancelling`、`cancelled` 和 `reconcile_required`。保留已存草稿和云盘文件，回执不明只读核对。清退期间不重发。
- 新任务使用新消息编号。四条直聊指令不接受补做参数。经授权的 Studio MCP 续接使用 `scope=all`、原模式、相同来源及 `resume_from`。全平台日常任务补做时另传 `accounts`，仅选未交付且未开始外写的账号。严格批次不能跨模式续接。准备检查点复验策略、核准内容、素材与门禁，重新生成临时音频，不恢复在途推理。旧版无检查点的失败批次不能直接续接。
- 观察器按工作流和真实进度去重。释放租约、等待空闲关机、其他业务接管和实测停机分别播报。共享窗口按本批持有区间核算，不能把其他业务的开机时间计给本批。无法核验清退时先对账，不强制关停其他业务。
- 开场与正文分别核验，禁止将无依据的亲历或耗时写成事实。分镜修订只替换失败字段，随后重验整份脚本。模拟或预览不构成平台收件或真实推理证据。

## Studio 5.3.1 生产入口与回执

1. 仅由宿主在业主确认有效清单后按批次各调用一次 `studio_run_workflow`，显式传入 `scope`、`mode`、`use_llm=true` 和确认摘要。直接调用 MCP 时，`scope=all` 省略 `mode` 仍默认严格验收。研究、预览、内部审稿不提交。制作授权只允许预算内算力、三平台草稿及独立回读、八套云盘人工包，禁止自动公开发布。
2. 将确认消息的稳定编号放入 `client_request_id`。以返回的 32 位 `workflow_id` 查 `studio_job_status`。缺号时按同一请求编号找回，或只读查询 `active=true`、`recent=true`。禁止猜最新一条或改题重发。跨十分钟也复用同一请求编号，参数冲突须先对账。12 位 `content_id` 用于作品，`external_id` 用于原平台回读。旧 `job_id` 仅在原上下文兼容。查错类型或缺记录返回业务错误 `code=-32004`，客户端应检查 `ok` 与 `error`。
3. 定向换题严禁使用全局单题参数。仅独立授权的全局单题接口才传 `topic`、`topic_version`（如 `topic-8-v2`）和 `evidence_urls`。配置 `STUDIO_APPROVED_TOPICS_DIR`，生产同时设置 `STUDIO_APPROVED_TOPICS_DB`。核准标题、来源、有效期和单独制作授权须一致。版本化的交接文件由受信任的选题服务写入，官方文章使用无重定向的 HTTPS 正文页。默认只收政府来源，可在私有环境通过 `STUDIO_TRUSTED_SOURCE_HOSTS` 补充精确域名。缺证返回 `zhihu_evidence_required`，不切换题目。萌宠号保留本赛道。采纳选题本身不授权花费或建稿。
4. 根据 `progress.events` 的 `seq` 和时间播报，区分渲染与过审、原编号与回读、清单核对与下载复算、释放租约与关机。账单观察器每 5 秒核对已闭合的算力区间，没看到覆盖释放时刻的关机记录就保持待确认。进度写入遇数据库锁可能省略个别事件，优先保证任务清退。回执不明时仅按原编号只读对账。
5. 常规归档记录本地 SHA-256 与云端清单核验。独立验收时运行 `python -m content_platform.studio.audit_download 'platform/YYYY-MM-DD-主题'`，下载并比对内容摘要，只有返回 `verified=true` 且退出码为零才算回读通过。聊天预览不算交付。离线模拟无法证明真实平台、支付或生成效果。

### 生成与终审边界

自媒体制品只能由 Studio v5.3.1 正式工作流生成。严禁自行出图、调用旧版脚本、生成纯色文字图或用 HTML、组件、机器人文稿冒充公众号、知乎、掘金、小红书、视频制品。内部研究只能交建议或审稿意见，必须标记内部未验收。工具运行成功、预览可见、历史台账、单项勾选不等于本次审核通过。没有同一工作流、账号、作品版本的 Studio 正式回执和对应门禁证明，禁止声称审核通过、已完成或已交付。草稿须有原平台独立回读，人工包须有云盘清单回读。严禁自动公开发布。

- 三个图文账号对封面、两张插图的原始底图和成图可见区域复核熵、对比度和分区纹理。只允许经过尺寸、节点、连线核验的受控流程图使用专门规则。小红书逐卡检查真实图带与流程图。照片检查属于必要条件，仍须通过语义审核、深度、隐私和可见的 AI 声明等门禁。
- 日常排期走统一工作流。使用 `studio_generate_bundle` 处理指定外部选题时传入 `topic_version` 和 `evidence_urls`，命令行 `generate` 对应 `--topic-version` 和可重复的 `--url`。单件工具不授权绕行。归档复用前逐件比对本次来源及审核记录。
- 生产视频只接受四步推理，按模式和账号核对真实镜头数。六步对照仅用于离线测试。混音前复核曲目，终审核对账号文案、AI 标识、平台安全、音视频与素材清单。云盘交付须绑定本次终审证据，任一项缺失都需阻断。

## Studio v5.3.1 快速入口

- 本地先运行下方测试，再阅读 [操作指南](skills/studio-ops/SKILL.md) 和 [双语交接说明](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)。离线样例只能用来验证流程，不能用于正式交付。
- 知乎选题在撰稿前检查可信来源。审片网络超时只重审原件，单列推理、传输与审片耗时。生产实测由业主发起。
- `python -m content_platform.studio.cli strategy` 查看当前排期。周一自动复盘结合自有表现、公开热度和同赛道样本。竞品采集禁止使用发布账号会话。
- “开始今日自媒体”先列出今天的排期，确认后再执行。“开始全平台自媒体”覆盖 11 个账号。两者均可能创建真实草稿和云端文件。用 `studio_job_status` 跟踪返回的任务编号，逐项核对，不盲目重试。
- 从回环或已授权的 NetBird 连接登录 `/dashboard`，检查系统健康、作品、趋势、周策略和任务审计。标记“已发布”只记录人工确认。
- 在“作品交付”按北京时间选择日期或区间，点击平台查看该账号的作品和表现，再点取消。默认仅看当前有效交付，勾选“包含历史记录”可追溯退役、未核验或未就绪的作品。

## 共享显卡与动态视频

v5.3.1 保留 16 个 MCP 工具、七套账号模板、微信互导和题材选曲。共享显卡默认关闭。启用 `STUDIO_GPU_MODE=auto` 前，所有使用同一卡的入口必须遵守同一个 `STUDIO_GPU_ADMISSION_LOCK` 文件锁。关机监控仍需独立租约。

- 单批从取得锁开始最多 45 分钟，较短的预算优先。控制器在目标盘可用空间低于 5 GiB 时拒绝写入。结束、异常和超时均应清理本批临时制品，释放锁与租约，另行核实关机。
- 核对公众号原图、缩放副本及视频尾帧前中后三次解码。视频号太阳码须登记原图、账号、版本和码区。比对点阵与清晰度，未独立确认扫码落地时保留 `qr_destination_verified=false`。
- 历史已保存及未确认草稿自动参与排重，`STUDIO_EXCLUDE_DRAFT_JOBS` 仅补充指定任务。标题或正文的五字符片段覆盖较短文本的 80% 时停止写入，按原内容编号核查。相同请求在排队、运行及结束后 10 分钟内复用工作流编号。超时后只用原 `job_id` 查询 `studio_job_status`。排重提示中的 `original_job_id` 是内容编号，供查原包及外部回执。
- “本月 GPU 算力”按北京时间合并已确认的开关机区间，每小时按 2.05 元估算。使用 `STUDIO_GPU_BILLING_PATH` 接入私有记录。缺失、未闭合或无效记录须先核查，实际费用以供应方账单为准。

- 仅对实际使用 Wan 的账号按上表核对首帧和真实动作数。默认 `STUDIO_WAN_STEPS=4`，6 仅用于对照。每段 49 帧、16 fps，原生分辨率审查第 0、24、48 帧，三项均须至少 8.5，布尔项全部通过。每镜首帧可独立重画两次，动作重绘全批四次，单镜上限见上方规则。
- 在管理台总览和交付详情核对实际渲染后端、动态镜头数、审片分、降级原因和分摊费用估算。只有 `digital_24g_wan22` 标识经审片的动态制作。回退成片仍须通过原有全部门禁。
- 参阅[部署与验收说明](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)配置独立 Linux 服务、核对模型许可和真实开关机记录。离线测试不能证明目标机器已完成 ComfyUI 出片或自动关机。

**交付边界**　掘金、知乎和公众号仅进草稿箱。小红书及七个视频账号只生成手工包。全部归档到 `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-主题>/`，知识库保持只读。没有终审证据或任一硬门禁失败都要停止交付。

| 账号 | 成品规格 | 要点 |
| --- | --- | --- |
| `juejin` | 封面 1280 × 720，1800–2800 字 | 实用 AI 小工具、可执行短代码和结果核对，至少 3 幅正文图 |
| `zhihu` | 封面 1280 × 720，1800–2800 字 | 从生活疑问入手、对比表和可核对引用，至少 3 幅正文图 |
| `wechat` | 封面 900 × 383，1800–3200 字 | 职场小困扰、安全裁切和排查清单，至少 3 幅正文图 |
| `xiaohongshu` | 1080 × 1440，5–7 张 | 摄影封面、每卡一步、流程图和对照核查 |
| `bilibili` | 1920 × 1080，60–90 秒 | `bili_explainer` · 横屏章节条，左侧大纲树，右侧实操 |
| `douyin_ai` | 1080 × 1920，35–45 秒 | `ai_chat_demo` · 可抄口令、结果拆解与纠错对比 |
| `douyin_pet` | 1080 × 1920，30–50 秒 | `warm_journal` · 暖光相纸与柔和溶解，保留兽医免责 |
| `shipinhao` | 1080 × 1920，45–75 秒 | `light_magazine_split` · 米白职场杂志分屏对照误区与做法 |
| `kuaishou` | 1080 × 1920，30–45 秒 | `street_bold_sticker` · 生活实景配黄黑步骤贴纸 |
| `youtube_shorts` | 1080 × 1920，30–55 秒 | `yt_clean_tech` · 通透留白、英文关键词高亮和细进度条 |
| `tiktok` | 1080 × 1920，25–45 秒 | `tiktok_kinetic_pop` · 英文快切，逐词弹跳字幕落在画面下半部 |

三端长文从 2200–3000 字母稿分开改写，按汉字和连续英数字词计数，不计图片标记和链接网址。每篇独立制作横封面、手绘流程图及两幅小节图。封面终审至少 8.5 分。视频使用多镜头背景、动态转场、烧录字幕和人声自动闪避混音。海外成片的脚本、配音与字幕全英文，双语说明仅留在粘贴卡。

### 从选题到验收

1. 掘金用短代码演示实用工具。其余十个账号面向初学者，萌宠专号只讲养宠。比如写“开完会总漏事？”时，先用三条模拟记录演示如何核对任务和日期。`PlainLanguageGate` 检查大众内容正文或旁白前 30 个字符的困扰、问题或收益，并拦截标题中的工程黑话及密集未解释术语。
2. 用 `studio_sync_metrics` 刷新自有数据，再用 `studio_review_week` 生成周策略。在管理台“每周策略”查看 `pre_analysis_report` 中的来源状态、样本数、热点、同类作品结构和本号近 30 天表现。对比大众科普、手机办公、生活妙招、AI 趣闻和萌宠日常的相关样本数，排除娱乐八卦和敏感内容。缺测留空，受限来源单列。
3. 七个视频账号各用上表中的独立模板。抽取成片画面核对构图、字幕与转场，在 `receipt.json` 中确认 `visual_recipe.template_id`、`visual_recipe.reason` 和实际渲染器。
4. 按[交接指南](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)安装四类基础配乐及轻快生活、俏皮萌宠曲目。选题和旁白共同决定候选曲目，先排除禁配项，再轮换。展开交付卡的“画面与选曲理由”，对照 `bgm.id`、`bgm.semantic_pool` 和 `bgm_match_reason`。
5. 微信互导只使用已核对归属的自有官方原图。在服务的私有环境中设置 `STUDIO_SHIPINHAO_QR_FILE` 供公众号文末卡片使用，设置 `STUDIO_WECHAT_MP_QR_FILE` 供视频号独立尾帧使用。缺图时使用文字提示。二维码原图及带码证据均不得进入公开库。
6. 从平台独立回读公众号草稿末图，核对 `cross_promo_qr_embedded`。视频号检查成片尾帧和 `outro_qr_embedded`。分别核实云端清单及终审，离线测试无法证明线上结果。

这个仓库只包含公开源码、规则、示例配置和工具脚本，不包含作者个人 cookie、浏览器状态、API Key、代理节点、账号数据、作品、截图、日志或数据库。

### Studio 离线快速上手（无需 Cookie 或 API Key）

```bash
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
python -m pip install -e .

# 1. 运行隔离的离线示例，示例不代表生产门禁已通过
python -m content_platform.studio.cli demo --output ./studio_demo_out --no-video

# 2. 运行 Studio 单元测试（无需任何私有配置）
python -m unittest discover -s tests/studio -v

# 3. 检查任意文本的企业脱敏与 AI 合规门禁
python -m content_platform.studio.cli check-gates --platform wechat --file draft.md --redact
```

### MCP 服务与客户端接入

为服务与代理分别通过私有环境指定 `STUDIO_AUTH_TOKEN_FILE`，仅允许服务账号读取。配置独立的 `STUDIO_WORKSPACE`，在仓库根目录运行下方命令。默认仅监听回环，可用 SSH 本地转发。代理默认连接本机端口 `18862`，客户端超时也设为 300 秒。鉴权值不得写入命令、客户端示例或仓库。

需要 NetBird 直连时，在私有环境中把 `STUDIO_EXTRA_BIND_HOST` 设为该设备的 RFC 6598 接口地址，同时保留回环监听。限制可访问的对等设备。两个入口共用会话管理和账本，未认证访问管理台、管理接口、健康检查和 MCP 均应返回 401。不要开放公网监听。

```bash
python -m content_platform.studio.cli serve
```

```json
{
  "mcpServers": {
    "media-studio": {
      "command": "python3",
      "args": ["-u", "scripts/media_studio_mcp_proxy.py"],
      "env": {"STUDIO_PROXY_TIMEOUT": "300"}
    }
  }
}
```

## 旧版工具箱参考

以下通用工具、渠道表、绑定与夜间任务示例保留旧版开发背景，部分发布模式已过时。Studio v5.3.1 应按上方 11 账号表及操作指南执行，禁止调用旧版自动发布或上传脚本。

## 适合解决什么问题

- 多平台运营时，容易把同一主题、同一模板、同一视频反复套用。
- 内容缺少钩子、干货、真实素材和明确 CTA，导致阅读、完播、收藏和涨粉低。
- 视频容易出现无 BGM、人声被 BGM 压住、字幕遮挡、画面和文案不匹配。
- 发布器显示成功，但后台没有真实草稿或作品。
- 项目目录混入 cookie、账号数据、作品和运行记录，无法安全分享给他人。

本项目的核心目标不是“一键乱发”，而是“运营先行 + 内容生成 + 可执行门禁 + 可回查证据”。

## 核心工作流

1. 账号与赛道分析：读取账号定位、历史表现、平台状态和增长策略。
2. 趋势与选题：结合平台内数据、同赛道账号、多平台热榜、搜索趋势和历史去重。
3. 内容规划：确定数量、内容形式、标题、hook、脚本、素材、封面、发布时间。
4. 内容生成：生成长文、图文、知识卡、短视频脚本、标题、正文、标签、SEO/GEO。
5. 媒体制作：匹配真实素材或合规生成素材，制作图片、知识卡、配音、字幕、BGM、视频。
6. 质量门禁：检查 preflight、recipe、工具调用、素材授权、BGM 指纹、字幕安全区、重复度、平台格式。
7. 发布或交接：Studio 仅允许图文草稿和人工交付包。
8. 发布后复盘：采集播放、阅读、点赞、评论、收藏、转发、涨粉、完播等数据，反向更新增长策略。

## 新增的强约束层

当前版本已经把“规则写在文档里”升级为“规则必须进入代码门禁”：

- `preflight_manifest`：证明已经读取规则、策略、素材需求和发布约束。
- `content_recipe`：长文、图文和知识图块必须说明结构、模板变化、插图绑定、首屏承诺和 7 天疲劳检查。
- `visual_recipe`：视频必须说明模板族、效果模块、分镜素材匹配、视觉差异化和跨平台防复用。
- `tool_invocation_manifest`：内容包必须记录计划调用和实际调用的工具，避免只靠 Agent 记忆。
- BGM 门禁：必须是真实网络乐器音乐，记录来源、授权和指纹；禁止静音、合成兜底和重复用曲。
- 媒体交付门禁：视频和封面必须独立 `MEDIA:<absolute_path>` 交付，不能塞在长文本尾部。

## 支持的平台

国内平台：

| 平台 | 默认模式 | 内容类型 |
| --- | --- | --- |
| 公众号 | 草稿/API/Hermes adapter | 长文、GitHub 精选、热点文章、知识卡 |
| 快手 | Studio 仅人工交付 | 知识卡视频、真实素材短视频、微案例 |
| B站 | handoff 包 | 16:9 横屏教程、知识视频、案例视频 |
| 知乎 | 草稿/文章包 | 深度回答、观点分析、经验复盘 |
| 掘金 | 草稿/文章包 | 技术文章、开源项目解读、工程经验 |
| 抖音 | handoff 包 | TikTok 本地化搬运、猫咪内容、短视频 |
| 视频号 | handoff 包 | 微信生态短视频、知识卡、案例视频 |
| 小红书 | handoff 包 | 图文、知识图块、短视频组合 |

国际平台：

| 平台 | 默认模式 | 内容类型 |
| --- | --- | --- |
| X/Twitter | 自动/草稿，按配置 | 短帖、链接分享、增长实验 |
| YouTube | handoff 包 | Shorts、横屏教程、知识视频 |
| TikTok | handoff 包 | 热门素材分析、本地化短视频 |
| Dev.to | 草稿/API | 英文技术文章 |
| Bluesky / Mastodon / Nostr | API 或草稿 | 短帖、链接分享 |

百家号和今日头条当前不作为主流程平台。

## 安装

### Windows PowerShell

```powershell
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
.\install.ps1
python scripts\onboard_operator.py
```

### macOS / Linux

```bash
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
./install.sh
python scripts/onboard_operator.py
```

基础验证：

```bash
python -m content_platform.cli project-audit
python scripts/validate_channel_rulebook.py
pytest -q
```

## 新手绑定账号

安装后运行：

```bash
python scripts/onboard_operator.py
```

只检查当前状态：

```bash
python scripts/onboard_operator.py --check
```

查看单个平台说明：

```bash
python scripts/onboard_operator.py --platform wechat
python scripts/onboard_operator.py --platform kuaishou
python scripts/onboard_operator.py --platform bilibili
python scripts/onboard_operator.py --platform xiaohongshu
python scripts/onboard_operator.py --platform youtube
python scripts/onboard_operator.py --platform tiktok
```

## 常用工具

```bash
# 项目隐私和安全审计
python -m content_platform.cli project-audit

# 渠道规则校验
python scripts/validate_channel_rulebook.py

# 图片提供商 smoke test，不打印密钥
python scripts/smoke_image_provider.py --providers pollinations,cloudflare,auto

# 视频 recipe 校验
python scripts/validate_visual_recipe.py --recipe /path/to/visual_recipe.json

# BGM 指纹去重
python scripts/check_bgm_uniqueness.py /path/to/render_dir --platform kuaishou

# 平台选题独立性检查
python scripts/check_platform_topic_independence.py 20260807 --platforms wechat,kuaishou,bilibili

# 同平台同赛道爆款完整拆解（缓存7天；缺真实证据会阻断）
python -m content_platform.cli viral-breakdown \
  --platform zhihu --platform juejin \
  --sample-file ./samples/article.json \
  --output data/intel/viral_breakdown_latest.json

# 手工发布后写入跨平台选题账本，避免下一批次重复选题
python -m content_platform record-manual-publication --platform kuaishou --topic "..." --topic-fingerprint "..." --external-id "..."

# 独立发送媒体文件，目标从 HERMES_DELIVERY_TARGET 读取
python scripts/deliver_media.py "视频交付" /path/to/final.mp4 /path/to/cover.jpg
```

## 隐私和公开分享边界

不要提交或分享：

- `config.json`
- `.env`、`secrets/`
- `data/`
- `cookies/`
- `logs/`
- `artifacts/`
- 浏览器 profile
- 账号截图、作品、数据库、发布记录
- cookie、API key、token、代理节点

分享给朋友时，建议只分享 GitHub 仓库或由发布脚本生成的干净包。更多说明见 [docs/PUBLIC_DISTRIBUTION.md](docs/PUBLIC_DISTRIBUTION.md)。

## 旧版 Hermes / Agent 流程（历史参考）

Hermes 或其他 Agent 执行自动任务前必须先做：

1. 读取固定《账号增长策略》。
2. 运行 `performance-cycle` 刷新真实数据。
3. 调用能力检查或 MCP `capability_status`。
4. 每个平台生成独立 `platform_source_matrix`。
5. 同平台同赛道爆款深拆必须进入 `viral_breakdown`；每天轻扫、每周深拆、缓存7天。
6. 内容包必须包含 `preflight_manifest`、`content_recipe` 或 `visual_recipe`、`tool_invocation_manifest`。
7. 自动发布平台必须 postcheck；手工平台只能输出 `handoff_pending`。

如果任何门禁失败，先修复并重跑；连续失败则标记 `blocked`，禁止绕过。

## 开发验证

```bash
python -m py_compile content_platform/content_recipe.py content_platform/video_recipe.py scripts/mix_bgm_with_gate.py
pytest -q
python -m content_platform.cli project-audit
python scripts/validate_channel_rulebook.py
```

## Trend Intelligence Cache

`overnight-prepare` stores one public-metadata trend snapshot per freshness window and reuses it for later platform selection. The snapshot preserves every source status, including failures and degradation; a cache never turns an unavailable source into a verified signal.

Each candidate now carries a platform-scoped `platform_source_matrix`, a historical-fit calibration score, and an optional breakout marker calculated against the previous snapshot. Downstream quality gates still decide whether evidence is sufficient to generate or publish. The intelligence layer collects and ranks only; it never changes login state or publishes content.

## Overnight Reliability (legacy)

The overnight workflow uses durable `state.json`, an append-only event journal,
and a separate systemd heartbeat supervisor. The supervisor can recover stale
leases and reconcile existing work, but it never creates new content or
retries publication. Start platform evidence in `shadow` mode and move to
`enforce` only after a real observed batch proves all due collection lanes.

## License

请根据各平台规则和素材授权自行合规使用。本项目不会替你授权第三方素材、音乐、账号或平台接口。
