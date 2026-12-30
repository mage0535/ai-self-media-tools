# Installation guide

[中文](INSTALL.md) · [English](INSTALL.en.md) · [Home](../README.en.md)

Public release `1.1.0` uses Studio engine `5.3.1`. These Bash examples require Python 3.11 or later.
Use separate environments for lightweight installation and video production. Keep tests away from live account data.

## 1. Lightweight installation and offline demo

Start at the root of an extracted source archive or checkout. Installation requires a package index or local dependency mirror.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
content-platform --version
python -c "from content_platform.studio import __version__; print(__version__)"
content-studio demo --output ../studio-example --no-video
```

To test a wheel instead, install the actual wheel file in a clean environment in place of `python -m pip install .`.
The example uses an isolated sample note, offline sources and simulated delivery.
Look for `mode=offline_mock_demo` and inspect the files at `brief_path` and `bundle_dir`.
This command does not render a production video, connect an account or save a remote draft.
An offline pass does not establish production readiness.

## 2. Full video environment from source

Use a complete checkout and a separate virtual environment. Install Node.js and npm, Chromium or Chrome, FFmpeg and FFprobe.
Remote delivery also requires rclone and separate authorization. Install fonts for the required languages.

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

The frontend source tree supplies `remotion_studio/index.jsx`. Install the Node dependencies separately.
Covers and cards use the Playwright Chromium build. These path settings apply to Remotion.
If the project lives elsewhere, set `STUDIO_REMOTION_DIR`. Set `STUDIO_CHROMIUM` when the browser is outside the executable search path.
Keep both settings local. A full video test needs a reviewed storyboard, real speech, model review, authorized media and a render receipt.

## 3. Private service and storage

- Place `STUDIO_WORKSPACE` outside the checkout. Keep personal notes read-only. Isolate demos, tests and production.
- A local host can manage `content-studio mcp-stdio`. For HTTP, configure `STUDIO_AUTH_TOKEN_FILE` privately for the service and proxy, limit access to the file and restrict the listening interface.
- Verify the engine version with `initialize` and the 16 tool definitions with `tools/list`. Keep credentials out of commands, examples, logs and release bundles.
- Authorize speech, review services, account sessions, official code images and cloud storage separately. See [provider requirements](CONTINUOUS_DEVELOPMENT_STUDIO.en.md#provider-requirements-and-verification) and the [voice contract](STUDIO_VOICE_BRIDGE.zh.md).
- Narrative rendering requires configured compute. CPU demonstrations can still involve paid authoring, speech or review services.

## 4. Troubleshooting

| Symptom | Next step |
| --- | --- |
| Output overlaps protected data or a linked path | Use a new ordinary directory away from notes and production data. |
| Frontend or renderer unavailable | Check the source tree, npm dependencies, browser permissions and local paths. |
| Code image, source or authorization rejected | Supply approved evidence. Do not substitute text or placeholders. |
| Missing response after submission | Recover the workflow by the original request ID, then reconcile the external receipt. |

Preserve historical records and checkpoints. Test recovery on a separate copy before migration.
For the earlier toolkit, see the [legacy guide](PROJECT_GUIDE.en.md).
