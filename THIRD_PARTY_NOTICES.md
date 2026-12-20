# Third-Party Notices

SpeakMore 自身以 [MIT](LICENSE) 许可发布。下面列出仓库直接使用或依赖的第三方组件及其许可证，作为分发时的说明。执行时以各组件包内 `LICENSE` 与官方仓库为准；完整传递依赖见 `requirements.txt`、`desktop/package-lock.json`。

## Python 运行时依赖（`requirements.txt`）

| 组件 | 版本 | 许可证 |
|---|---|---|
| numpy | 2.2.4 | BSD-3-Clause |
| sounddevice | 0.5.4 | MIT |
| soxr（python-soxr） | 1.1.0 | LGPL-2.1-or-later（含 PFFFT 部分许可证） |
| websockets | 12.0 | BSD-3-Clause |
| httpx | 0.27.2 | BSD-3-Clause |
| comtypes | 1.4.17 | MIT |
| sherpa-onnx | 1.13.8 | Apache-2.0 |
| sherpa-onnx-core | 1.13.8 | Apache-2.0 |

## Python 打包依赖（`requirements-build.txt`）

| 组件 | 版本 | 许可证 |
|---|---|---|
| PyInstaller | 6.22.3 | GPL-2.0-or-later，附引导程序例外条款（生成的产物不受 GPL 约束） |
| Pillow | 12.0.0 | MIT-CMU |

## 桌面端依赖（`desktop/package.json`）

| 组件 | 版本 | 许可证 |
|---|---|---|
| electron | 44.9.0 | MIT |
| electron-builder | 26.15.3 | MIT |
| react / react-dom | 18.3.1 | MIT |
| vite | 7.3.7 | MIT |
| @vitejs/plugin-react | 5.1.1 | MIT |
| typescript | 5.7.2 | Apache-2.0 |
| lucide-react | 0.468.0 | ISC |
| concurrently | 9.1.0 | MIT |
| wait-on | 8.0.1 | MIT |
| @types/react | 18.3.18 | MIT |
| @types/react-dom | 18.3.5 | MIT |

## 可选本地 ASR 模型（不随仓库分发）

本地引擎需要用户自行下载模型并放到 `%LOCALAPPDATA%\Voicedict\models`（或通过 `local_model_dir`、`local_vad_model`、`local_refine_model_dir` 配置）：

| 模型 | 来源 | 许可证 |
|---|---|---|
| `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17` | k2-fsa/sherpa-onnx 发布的 SenseVoice 模型（算法与权重来自 FunAudioLLM/SenseVoice） | MIT / Apache-2.0 工具链，以发布页为准 |
| `silero_vad_v5.onnx` | snakers4/silero-vad | MIT |
| `sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25`（可选音频复核） | k2-fsa/sherpa-onnx 发布的 Qwen3-ASR 转换模型 | 以模型发布页许可为准 |

## 云端服务

默认云端识别与文字校对通过阿里云百炼（DashScope）API 提供，不包含在仓库中，也不受本项目许可证约束；使用需自备 API Key，并遵守阿里云服务条款，按实际调用计费。`local-http` 引擎对接用户自行部署的本机 OpenAI 兼容服务，仓库不包含该服务及其模型。

## 品牌与图标

`desktop/assets/` 中的图标由仓库内的 `vdict/brand_assets.py` 生成，作为本项目资产随仓库以 MIT 许可提供。
