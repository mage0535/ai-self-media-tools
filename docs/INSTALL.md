# 安装指南

[中文](INSTALL.md) · [English](INSTALL.en.md) · [返回首页](../README.md)

适用发行版 `1.1.0`，Studio 引擎 `5.3.1`。本页使用 Bash 示例，要求 Python 3.11 或更新版本。
先选轻量环境或视频环境，分别使用独立的 Python 虚拟环境。不要在存放账号凭据或正式交付的目录中试跑。

## 1. 轻量安装与离线演示

以下命令在已解压的源码目录或仓库根目录运行。首次安装需联网或提供离线依赖。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
content-platform --version
python -c "from content_platform.studio import __version__; print(__version__)"
content-studio demo --output ../studio-example --no-video
```

只使用已构建的 wheel 时，在空环境将 `python -m pip install .` 换为安装实际 wheel 文件。
示例使用独立便签、离线选题和模拟交付。输出包括 `mode=offline_mock_demo`、简报、内容包和检查结果。
请在输出目录之外检查返回的 JSON，按 `brief_path`、`bundle_dir` 查找制品。
没有生成正式视频、没有登录账号，也没有写入平台草稿箱。通过示例不代表真实账号已就绪。

## 2. 源码视频环境

在一份完整源码中，新建另一套环境。需另装 Node.js 与 npm、Chromium 或 Chrome、FFmpeg 和 FFprobe。
启用远端交付还要安装 rclone 并单独授权。配置能显示所需中英文的字体。

```bash
python3 -m venv .venv-video
source .venv-video/bin/activate
python -m pip install -e '.[studio-media]' playwright
python -m playwright install chromium
npm ci --prefix remotion_studio
node --version
ffmpeg -version
ffprobe -version
rclone version
python -c "from PIL import Image; import cv2, onnxruntime, edge_tts, playwright"
```

`remotion_studio/index.jsx` 和对应 Node 依赖来自前端源码目录。安装 Python 包不会自动安装它们。
封面与图卡使用 Playwright 的 Chromium。以下浏览器路径变量仅供 Remotion 使用。
若前端不在默认位置，设置 `STUDIO_REMOTION_DIR`。浏览器不在搜索路径时设置 `STUDIO_CHROMIUM`。
两者都只在本地环境设置。验证完整视频还需正式分镜、配音、模型审查、合规素材及合成回执。

## 3. 私有服务与存储

- 将 `STUDIO_WORKSPACE` 放在源码目录之外。个人笔记目录仅供读取，演示、测试和生产各用独立工作区。
- 使用 `content-studio mcp-stdio` 时由本地宿主管理进程。HTTP 服务与代理分别在受控环境配置 `STUDIO_AUTH_TOKEN_FILE`，限制文件访问，仅绑定受控接口。
- 核对 `initialize` 返回引擎版本以及 `tools/list` 返回的 16 项工具。不要把凭据写入命令、示例、日志或发行包。
- 配音、审片、账号会话、图码原图和云盘目的地需按用途授权。参阅[来源权限与验收](CONTINUOUS_DEVELOPMENT_STUDIO.zh.md#来源权限与验收)与[语音适配](STUDIO_VOICE_BRIDGE.zh.md)。
- 不配置 GPU 就不能运行需要推理的情景镜头。知识演示可使用 CPU 渲染，模型、浏览器和语音服务仍可能收费。

## 4. 常见检查

| 现象 | 下一步 |
| --- | --- |
| 输出目录冲突或链接被拒 | 换一个新的普通目录，远离笔记与生产数据 |
| 缺少前端或渲染器 | 检查前端源文件、npm 依赖、浏览器执行权限及环境路径 |
| 图码、来源或授权未通过 | 提供经过核准的资料，禁止以占位图或文字提示代替 |
| 已提交但未收到回复 | 按原请求编号查找工作流，再核对外部回执 |

迁移时保留历史台账与检查点，先在隔离副本验证恢复。旧通用工具箱见[历史指南](PROJECT_GUIDE.zh.md)。
