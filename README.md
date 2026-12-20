# SpeakMore for Windows

[![CI](https://github.com/2010550zlt-gif/speakmore/actions/workflows/ci.yml/badge.svg)](https://github.com/2010550zlt-gif/speakmore/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

SpeakMore 是一款面向 Windows 的快捷键听写工具：按住 `Ctrl+Shift+V` 说话，松开后把识别文字一次投递到当前输入控件。主界面为 Electron + React/TypeScript，录音、识别、热键、剪贴板与本地数据由 Python 核心进程独占负责。

SpeakMore is a Windows push-to-talk dictation utility. Hold `Ctrl+Shift+V`, speak, release, and the final transcript is typed into the focused input. The UI is Electron + React/TypeScript; a Python core process exclusively owns audio capture, recognition, hotkeys, clipboard handling and local storage. Cloud recognition uses Alibaba Cloud Model Studio (DashScope) and may incur charges; the built-in logic test suite runs fully offline.

## 功能概览

- 默认 Message 模式（`qwen-audio-3.1-asr-flash-message`）：本机 SenseVoice 草稿与云端 Qwen 流式中间结果并行预览，松手后以完整云端定稿自动投递；云端失败时可手动复制通过检查的本机候选。
- 松手后约 150 ms 收起预览框，同时补录约 200 ms 尾音（随本次录音上传）；Esc 取消、切换模式与显式停止不补录。
- 热键默认 `Ctrl+Shift+V`（按住说话），可配置为长按空格等；`mode=quick` 跳过远端校对，`organize` 模式为可选文本整理（默认关闭）。
- 离线本地引擎：原生 SenseVoice + Silero VAD（`engine=local`），或本机 OpenAI 兼容 HTTP 服务（`engine=local-http`）；本地模型需自行下载。
- 数据与历史保存在本机 `%LOCALAPPDATA%\Voicedict`（可用 `VOICEDICT_DATA_DIR` 隔离），历史默认保留 30 天且可关闭；链路日志、用量估算与静态看板均在本地生成。
- 后台托盘与自动恢复：登录自启（可选）、独立守护进程与每分钟巡检恢复（需显式 `guard enable`），`sm guard status` 只读核验。
- 统一 CLI `sm.py`：配置、诊断、证据门禁、历史保全、打包等开发与运维操作。

## 环境要求

| 依赖 | 要求 |
|---|---|
| 操作系统 | Windows 10/11 x64（仅支持 Windows） |
| Python | 3.11 及以上；依赖见 `requirements.txt`（精确版本锁定，`sherpa-onnx` 与 `sherpa-onnx-core` 必须成对安装） |
| Node.js | 20 及以上（仅开发/构建界面需要）；依赖见 `desktop/package.json` 与 `desktop/package-lock.json` |
| 麦克风 | 听写与设备自检需要 |
| 云端 API Key | 默认云端识别/校对需要阿里云百炼（DashScope）API Key；不配置时可用本地引擎（需自备模型） |
| 可选本地模型 | SenseVoice int8 2024-07-17、`silero_vad_v5.onnx`，可选 Qwen3-ASR-0.6B；不随仓库分发 |

## 快速开始

```powershell
git clone https://github.com/2010550zlt-gif/speakmore.git
Set-Location speakmore
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

配置百炼 API Key（二选一，密钥不回显）：

```powershell
# 选项 A：当前会话环境变量（也可用 BAILIAN_API_KEY）
$env:DASHSCOPE_API_KEY = "<your-dashscope-api-key>"
# 选项 B：写入当前 Windows 用户的 DPAPI 加密存储
python sm.py key set --file <key-file>   # 或 --stdin
```

检查环境并开发运行界面：

```powershell
python sm.py doctor
python sm.py capabilities
cd desktop
npm ci
npm run desktop:dev
```

`npm run desktop:dev` 同时启动 Vite 页面与 Electron 壳；仅运行 Vite 不连接核心，无法验证全局热键。首次听写前请在设置中确认麦克风与热键状态。

### 本地引擎与模型（可选）

- 原生本地引擎 `engine=local`：把 SenseVoice int8 模型目录与 `silero_vad_v5.onnx` 放到 `%LOCALAPPDATA%\Voicedict\models\`（或 `python sm.py config set --set local_model_dir=... --set local_vad_model=...`），模型可从 k2-fsa/sherpa-onnx 发布页获取。默认路径为数据目录下的 `models/`，可用 `local_refine_model_dir` 启用音频复核（默认关闭）。
- 本机 HTTP 引擎 `engine=local-http`：自行部署 OpenAI 兼容的 `/v1/chat/completions` 回环服务（`local_asr_url` 默认 `http://127.0.0.1:8080/v1/chat/completions`），其 Bearer 密钥默认读取 `%LOCALAPPDATA%\Voicedict\api_key.txt`（`local_api_key_file` 必须是绝对路径）；`python sm.py local server-start --server-root <目录>` 可管理已有部署，`--server-root` 默认 `~/qwen-asr`。
- 本地引擎不回传云端，除非显式开启 `local_cloud_fallback`。

## 使用说明

- 按住 `Ctrl+Shift+V` 说话，松开后提交并投递；Esc 取消。长按空格模式可在配置中设为 `trigger=hold`、`hotkey={ctrl:false,alt:false,shift:false,vk:32}`，400 ms 后开始录音（`hotkey_hold_ms` 200–2000）。
- 关闭主窗口保持后台热键；托盘或菜单「完全退出」停止核心与恢复。`python sm.py app status --app <SpeakMore.exe> --json` 与 `python sm.py guard status --app <SpeakMore.exe> --json` 只读核验运行状态与后台守护。
- 链路日志：桌面「链路日志」页或 `python sm.py trace list --limit 5 --json`；单条用 `trace get --session-id <id> --json`。松手到发出输入看 `history list --details --json` 的 `timings.release_to_input_ms`。
- 常用配置：`python sm.py config get`、`python sm.py polish off/on/status`、`python sm.py config set --set mic_tail_ms=200`（写盘后需重启；以 `app status` 回执为准）。
- 看板：`python sm.py report` 读取本地会话库生成静态看板（可能含听写正文）；库损坏时按 `history check` → `diagnose` → `backup` → `recover --out <新库>` 处理，不要删库重建。
- 完整 CLI 参数、退出码与安全约束见 [docs/CLI.md](docs/CLI.md)。

## 隐私、费用与安全

- 本地数据默认位于 `%LOCALAPPDATA%\Voicedict`（历史库、配置、录音备份与链路日志）；可用 `VOICEDICT_DATA_DIR` 指向隔离目录。历史与看板可能含听写正文，公开发布前请确认访问策略。
- 云端识别与校对会把本次音频/文本发送到配置的模型服务并可能产生费用；`bench realtime/warm/http`、`polish-test/eval` 等命令在 `--yes` 前显示计划，并按 `validation/pricing.json` 做本地预算预留。日常听写不计入该预算台账。
- 开启 `mic_warm=true` 会让麦克风常开（Windows 显示占用指示），预滚音频仅留在内存环形缓冲，只有按键期间接入会话的音频会进入识别或保存；开启前请确认隐私影响。
- 凭证只从环境变量或当前 Windows 用户的 DPAPI 加密存储读取；不要提交真实密钥、`credential.bin`、`.env`、本地模型或录音。`.gitignore` 已排除常见私有产物，`.env.example` 仅作环境变量模板（程序不会自动读取 `.env`）。

## 测试与验证

```powershell
python -m pip install -r requirements-build.txt   # 逻辑门禁含图标测试，需 Pillow
python sm.py docs check
python sm.py gate logic
python sm.py evidence --json
node --test desktop/hud.test.cjs desktop/lifecycle.test.cjs
```

`gate logic` 完全离线（不访问麦克风、剪贴板、云端或用户历史），在临时快照上运行当前 392 项逻辑回归并写入运行目录 `validation/runs/<运行编号>/report.json`。`synthetic`、`device`、`human` 层必须用 `--evidence <目录>` 判定已有证据；本开源副本不附带本机运行证据与音频语料，无法据此重判通过。逻辑通过不代表真实麦克风准确率、物理热键或接收端回读验收。

开发约定、同步门禁与排障流程见 [docs/OPERATIONS.md](docs/OPERATIONS.md)、[docs/VERIFICATION.md](docs/VERIFICATION.md) 与 [AGENTS.md](AGENTS.md)；能力清单以 [docs/CAPABILITIES.md](docs/CAPABILITIES.md) 为准。

## 打包

```powershell
python -m pip install -r requirements-build.txt
python sm.py build
```

生成 Windows x64 安装包、便携版与 SHA-256 清单，默认输出到 `desktop/release/local-<时间戳>`；已有完整构建依赖时可用 `python sm.py build --offline --output <新目录>`。构建会执行 `npm ci` 并下载 Electron，默认使用官方源；国内网络可自行设置 `ELECTRON_MIRROR` 与 `ELECTRON_BUILDER_BINARIES_MIRROR` 环境变量。安装与启停授权独立于打包，详见 [docs/OPERATIONS.md](docs/OPERATIONS.md)。

## 开源副本说明

本仓库是从私有开发工作区整理出的开源副本，仅包含产品源码、离线测试、构建定义、通用文档、品牌资源与 `config.example.json` 示例配置。以下内容不在仓库中：用户历史库与正文导出、录音与音频语料、预算账本与调用回执、运行证据目录、含私人内容的按日期历史报告、安装包与构建产物。`config.example.json` 仅作配置字段参考，运行时配置始终位于数据目录。

项目结构、文档索引与设计边界见 [docs/README.md](docs/README.md)、[docs/CORE-CAPABILITIES.md](docs/CORE-CAPABILITIES.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 许可证

本项目以 [MIT License](LICENSE) 开源。第三方依赖与可选模型的许可说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；云端服务受阿里云百炼各自条款约束，不随本仓库分发。
