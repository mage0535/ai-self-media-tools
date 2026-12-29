# Studio 视频配音和可选开口主播

## 默认行为

Studio 按镜头独立合成真实人声。默认用 Edge-TTS，两路并发并沿用重试预算，按开场、问句和收尾小幅调整语速与音高。视频通路读取每段实测时长，压缩长静音后同步移动词边界。时间戳和原文能对应时使用词级高亮，缺词或读法不同时在该段内按短语分配。交付中的 `audio.speech` 分场记录引擎、剪掉的停顿毫秒数、对齐方式和有效词标数量。

转场点击、掠过和弹出声按镜头实际切点混入，保留独立的人声与配乐声压检查，最终母带仍按 −14 LUFS 验收。语音不可用、纯静音、时长越界或缺少正式渲染结果仍会阻断交付。

## 受信本机适配

两项适配都默认关闭。只在私有服务环境配置。设置本身不会安装模型、创建授权、下载权重或接管硬件。下述协议由本机适配进程实现，不能直接把厂商接口或任意网络地址填入。使用本机 Unix 流式套接字，路径须为绝对真实路径，套接字须由当前用户或系统管理员拥有、禁止其他用户写入，并核对实际对端身份。每次连接只收发一行 UTF-8 JSON。媒体字节用 Base64，不传文件路径。不要把原始请求、音频、形象或适配返回写到日志。

### 中文人声

- 显式配置 `STUDIO_TTS_ENGINE` 为 `indextts` 或 `cosyvoice`，同时指定 `STUDIO_TTS_SOCKET` 和已授权的 `STUDIO_TTS_VOICE_ID`。
- 逐段请求包含 `engine`、`voice_id`、`text`、`rate`、`pitch`、`format=s16le`、`sample_rate=24000`、`channels=1`、`word_boundaries=true`、`cpu_only=true`、`wake_gpu=false`。适配进程要核验音色授权并限制为 CPU。
- 返回须确认相同的引擎、音色、采样格式，且 `approved` 和 `cpu_only` 均为真，`pcm` 为裸音频，`words` 为按起始秒数递增的 `[[秒, 词], …]`。单次返回限 400 万字节，整条片的本机尝试共用 18 秒。未授权、超时、音频或词边界无效时整条回落到 Edge，防止一条片混用角色声线。

### 可选开口主播

仅无生成动作镜头的知识账号支持。显式启用 `STUDIO_PRESENTER_ENABLED=true` 并提供 `STUDIO_PRESENTER_SOCKET`、已授权的 `STUDIO_PRESENTER_ID`。仅授权本机适配进程可联系数字人服务。适配进程负责身份和音频授权、数字人优先准入、排他锁、释放与断连清退。Studio 不自行申请数字人租约，也不发送唤醒或中断指令。

1. 先发 `op=readiness`，只包含随机 `request_id`、`presenter_id`、`account`、`wake_gpu=false`、`queue=false`。须回显两个编号，确认 `approved=true`、`ready=true`、`busy=false`。首次检查不得持锁。忙碌时不发送音频。
2. 再发 `op=speak`，沿用上述编号和权限，附 `fps=24`、`format=s16le`、`sample_rate=44100`、`channels=2`、`clips`。两个片段分别对应成片混音前独立人声的开场 3–5 秒和尾段最多 4 秒，各带 `frames`、`pcm` 和裸音频 `sha256`。服务端必须再次检查准入，忙时立即返回，不能排队。
3. 成功返回须回显两个编号并确认 `approved=true`、`admitted=true`。按序返回两个 `clips`，每个含无声正方形 H.264 `mp4`、`audio_sha256`、`video_sha256`，以及经适配服务实际核验的 `identity_verified`、`lip_sync_verified`、`artifact_free` 和 `sync_offset_ms`。三项必须均为真，音画偏差绝对值不得超过 80 毫秒。Studio 复核摘要、帧数、时长、解码与局部动态。局部动态只能排除静帧，不能替代服务端身份和口型核验。
4. 整个请求和核验共用 25 秒。仅两段都通过才合成圆形画中画，保留原配音、字幕、内容演示、AI 标识和尾卡。未配置、未授权、繁忙、超时、证据缺失或合成失败则保持纯演示。查看 `presenter.state` 区分实际使用与回落。生产验收仍需授权真人资产、可信本机适配与实际合成样本，离线模拟不代表真人口型已验证。

## 离线验证

运行 `python -m pytest tests/studio/test_voice530.py tests/studio/test_presenter530.py`。其中 FFmpeg 测试使用合成图形验证首尾圆窗、静态拒绝和中段消失，不访问数字人生产服务。
