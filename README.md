# AI Self-Media Tools

[English](README.en.md) | 当前版本：`3.1.0` | [连续开发与交接文档（中文）](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md) · [Continuous Dev (EN)](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md)

Studio v3.1.0 将选题、内容审核、草稿交付和数据复盘串进同一个工作区。Hermes、OpenMausBot 和其他 MCP 客户端可共享一本 SQLite 账本，通过 16 个工具查看同一份排期、任务和回执。工具箱也支持在没有账号的环境里试跑。

## Studio v3.1 快速入口

- **第一次使用**可先运行下方离线示例，再阅读 [Studio 操作指南](skills/studio-ops/SKILL.md)。旧版技能和夜间任务示例仅供查阅。
- **查看排期**可运行 `python -m content_platform.studio.cli strategy`。本地首次读取会建立基础方案，不调用模型。周策略包含错峰日历、支柱配比、选题与角度、风格与标题模式、A/B 实验。
- **开始今日自媒体**会立即执行当天排期。**开始全平台自媒体**会覆盖全部 11 个账号。两者都会尝试真实草稿或云端交付，请先在私有环境配置相应权限。通过 `studio_job_status` 查询返回的任务编号。
- **查看结果**可通过回环地址的 `/dashboard` 打开管理台，核对健康、交付、四维趋势、策略与任务审计。登录后才能查看数据。“已发布”只记录人工确认。

| 交付方式 | 账号 | 验收依据 |
| --- | --- | --- |
| 仅存草稿 | `wechat`、`zhihu`、`juejin` | 草稿标识或编辑链接、成稿与归档回执 |
| 人工交付 | `xiaohongshu` | 五张 1080 × 1440 PNG、发布粘贴卡和回执 |
| 人工交付 | `douyin_ai`、`douyin_pet`、`shipinhao`、`kuaishou`、`bilibili`、`youtube_shorts`、`tiktok` | 带品牌片头片尾与烧录字幕的竖屏视频、封面、SRT、粘贴卡、剪映三轨草稿和回执 |

Studio 不直接公开发布。五项门禁拦截的作品不能交付。归档默认位于 `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-主题>/`，通过单向复制和远端逐文件路径、大小核对确认。知识库保持只读。详细接入、指标口径、失败处理和周任务见 [v3.1 交接文档](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)。

这个仓库只包含公开源码、规则、示例配置和工具脚本，不包含作者个人 cookie、浏览器状态、API Key、代理节点、账号数据、作品、截图、日志或数据库。

## Studio 沿用的 v3.0 能力

1. **统一基础设施与高并发性能层（`runtime.py` + `media.py`）**：
   - **单线程 Chromium 守护池**：通过独立 `BrowserWorker` 线程复用单一无头 Chromium（180s 空闲自动回收 + 错误重建），彻底消除高并发下的跨线程 Playwright 崩溃与冷启动开销，小红书多卡片与 Excalidraw 渲染批量完成。
   - **并行流水线 & 单遍编码**：趋势抓取 8 路并发 + 10 分钟 TTL 缓存；`generate` Stage 2 与 Excalidraw 架构图、小红书/花园/播客并行输出；`edge-tts` 4 路并发合成；短视频采用单遍 `ffmpeg -filter_complex` 与单遍 OpenCV + RapidOCR 预检，消除多次编解码损耗。
   - **SQLite WAL 持久连接与严格校验**：HTTP/Stdio 服务复用持久 SQLite 连接（`UPSERT` 幂等去重指标），`sync.py` 校验 `rclone lsjson` 完整文件名集合；统一工作区边界锁、SSRF 外网校验与路径锁原子写入（`atomic_write_*`），Cookie 健康检查收窄为只读文件解析。

1. **零 Cookie 一分钟运行体验（Mock Demo）**：一条命令离线产出选题简报、掘金/知乎/公众号（含 `doocs/md` 风格 Alert 与 `<figure>` 内联富文本 HTML）、Excalidraw `diagram.svg/png`、小红书 4 套主题 `1080×1440` 多版式卡片、个人数字花园 `index.md`（Schema.org JSON-LD + `checklist_kit.md`）、双人音频播客以及含剪映 `draft_content.json` 的萌宠科普短视频包。
2. **一源多端原生重构与真实草稿交付（1 Master -> 4 Native + Garden + Podcast）**：
   - **多模型 + 全文只读 KMM + Critique-Refine**：完整清洗 YAML frontmatter 防止元数据泄漏；支持 `/chat/completions` 与 `/v1/responses` 流式 SSE 路由、60s 熔断器，未过门禁自动带着 Hints 二次精修。
   - **掘金 / 知乎 / 公众号真实草稿箱**：默认全部 **Draft-Only**，支持掘金草稿 API + ImageX 配图、知乎 Playwright 草稿保存、公众号白名单代理上传素材并写入草稿箱；小红书继续代码级硬锁定 `manual-handoff`。
   - **小红书多主题多版式 3:4 卡片（`cards.py` + `diagrams.py`）**：词边界 `smart_xhs_title()` 杜绝英文词截断；支持封面标签区、步骤卡、Excalidraw 图解卡、对比卡与清单卡。
   - **个人数字花园与双人音频概览（`garden.py` + `podcast.py`）**：产出带 `TechArticle` JSON-LD、TL;DR 与可下载清单包（不再仅强制绑定行政模板）以及双主持人（`edge-tts` + FFmpeg `loudnorm`）中文音频播客。
   - **动态短视频与剪映草稿（`video.py` + `jianying.py`）**：支持 FFmpeg `zoompan` 动效、Pexels/Pixabay 无版权宠物 B-roll 补全、词级时间戳字幕烧录，并同步导出多轨道 `draft_content.json`。
3. **五重安全、合规与去 AI 味门禁（`content_platform/studio/gates.py`）**：
   - **EnterprisePIIGate**：阻断或脱敏手机号、身份证、邮箱、内网/私网 IP、密钥/Token、内部路径及自定义黑名单（`STUDIO_PII_BLOCKLIST_FILE`）。
   - **AntiSlopGate v2 & PlatformComplianceGate**：拦截 AI 套话、YAML 元数据泄漏、英文词截断与机械句长均匀（Burstiness）；阻断“全网最强/100%有效”等极限词及硬引流触发词。
   - **AIComplianceGate（GB 45438-2025）**：自动注入平台适配显式声明，并强制 FFmpeg 使用 `-map_metadata 0` 与 PNG `tEXt` 块保留隐式元数据（禁止 `-map_metadata -1` 抹除）。
   - **PetSafetyGate**：无需真人出镜，固定虚拟宠物 IP 形象表 + 无版权/AI 素材 + OpenCV / PySceneDetect 静帧检测，强制检查有毒喂养禁忌与兽医免责声明。
4. **只读 KMM 飞轮、中文痛点雷达 & 数据加权**：`scan` 融合 KMM 只读笔记、V2EX/DailyHot 中文热榜、GitHub Issues 痛点挖掘与近期播放/收藏权重反馈，并输出 4 项精简健康简报。

### Studio 离线快速上手（无需 Cookie 或 API Key）

```bash
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
python -m pip install Pillow requests

# 1. 运行端到端离线 Demo（生成 4 端草稿、小红书 3:4 PNG 卡片、萌宠分镜包与运行简报）
python -m content_platform.studio.cli demo --output ./studio_demo_out --no-video

# 2. 运行 Studio 单元测试（无需任何私有配置）
python -m unittest discover -s tests/studio -v

# 3. 检查任意文本的企业脱敏与 AI 合规门禁
python -m content_platform.studio.cli check-gates --platform wechat --file draft.md --redact
```

### MCP 服务与客户端接入

为服务与代理分别通过私有环境指定 `STUDIO_AUTH_TOKEN_FILE`，仅允许服务账号读取。配置独立的 `STUDIO_WORKSPACE`，在仓库根目录运行下方命令。远程使用时请先建立 SSH 本地转发。代理默认连接本机端口 `18862`，客户端超时也设为 300 秒。鉴权值不得写入命令、客户端示例或仓库。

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

以下通用工具、渠道表、绑定与夜间任务示例保留旧版开发背景，部分发布模式已过时。Studio v3.1 应按上方 11 账号表及操作指南执行，禁止调用旧版自动发布或上传脚本。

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
