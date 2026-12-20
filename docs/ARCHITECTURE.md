# 架构说明

## 1. 设计目标

- Windows 上按住热键说话，松手后把可用文本投递到录音开始时的输入位置；message 默认链路通过本机 SenseVoice 草稿实现实时预览，最终仍由百炼整段识别决定。
- 录音、识别、热键、剪贴板与本地数据只由 Python 核心负责；界面只做展示与设置。
- 1.0.0 源码默认云端 `qwen-audio-3.1-asr-flash-message`；录音中并行运行 SenseVoice + VAD 生成仅供预览的草稿，云端 WebSocket 持续接收完整音频并在松手后返回唯一最终稿，连接复用沿用原连接池。云端调用可能产生费用。另可选本机复核及认证回环 `local-http`；这些独立本地路径允许按配置在失败后回退云端，默认不保存音频。
- 失败可恢复、过程可追踪、结果可验证。

## 2. 进程与线程拓扑

```
Electron 主进程 (desktop/main.cjs)
├─ 主窗口 (React/TypeScript, desktop/src/main.tsx)
├─ 无焦点语音条 (desktop/hud.html)
├─ 托盘 / 单实例 / 登录项
├─ 独立看门狗，每 5 秒核验桌面进程，异常退出后静默拉起
└─ Python 核心子进程 (core_entry.py → vdict/service.py)
   ├─ 主线程：JSONL 请求循环
   ├─ 热键线程：低级键盘钩子 + RegisterHotKey 预留 (vdict/native.py `Hotkey`)
   ├─ asyncio 线程：云端 WebSocket/HTTP、本机 Qwen3-ASR HTTP、整理 (vdict/providers.py)
   ├─ 音频回调线程：sounddevice 采集与重采样 (vdict/audio.py)
   ├─ 本机解码线程：SenseVoice + VAD；可选独立 Qwen 复核线程 (vdict/local_stream.py)
   ├─ 剪贴板所有者线程：隐藏窗口及独立消息循环，避免 stdio 阻塞所有权通知 (vdict/native.py)
   ├─ UIA 工作线程：输入框解析与聚焦 (vdict/uia.py `UiaBridge`)
   ├─ 控制管道线程：命名管道服务 `sm session`，白名单转发 Service.request (vdict/control.py `ControlServer`)
   └─ SQLite：会话与调用记录 (vdict/storage.py `History`)
```

核心关闭时 Electron 按递增间隔重新创建核心并重装热键。确认为“完全退出”才写永久停止标记。普通 `before-quit` 记录未分类退出，系统会话结束使用短期标记，命令行停机和升级写明原因。桌面获取单实例锁后再处理停止标记。所有自动启动入口在创建核心前复核标记。

`desktop/recovery.ps1` 随安装包校验 SHA-256。当前用户的可选计划任务独立于桌面进程树。任务启动 Windows GUI 子系统程序 `SpeakMore.Recovery.exe`，由它以 `UseShellExecute=false` 和 `CreateNoWindow=true` 运行固定安装路径的 PowerShell 巡检脚本，并返回脚本退出码。这样可以在创建进程时避免分配控制台。脚本检查登录项、停止标记、会话进程和守护互斥量。最近十分钟的拉起尝试写入 `recovery.json`，避免每分钟启动新进程导致计数清零。事件日志限 256 KiB，保留上一份，记录时间、进程号、原因和启动来源，不写正文或音频。`guard status` 分开报告当前服务与巡检。

`History.status()` 将真实数据库健康、数据目录与错误经 status/trace.list/运行回执传给界面，损坏不能显示为普通空历史。数据库不可写时，已启用的会话与脱敏调用分别原子写入产品 history-pending 目录，恢复工具可合并；关闭正文历史不写应急正文。`vdict/history_recovery.py` 对新库恢复并持离线实例锁激活，保留原库及来源清单，不能从健康的新空库推断无数据损失。

图标由 `vdict/brand_assets.py` 在构建期生成 1024 px PNG 和独立小尺寸 ICO；窗口指定 ICO，托盘使用高清 PNG，外置 resources/speakmore.ico 用于快捷方式，避免只依赖旧 EXE 图标缓存。

部署模块 `vdict/deployment.py` 统一固定用户安装路径、安装包哈希、桌面/开始菜单快捷方式与登录项；`deploy check`/`guard status` 交叉比较直接注册表和 Windows StdRegProv，避免代理上下文与 Windows 登录服务视图不一致时误报。启动入口验收同时匹配安装文件、核心出生身份和当前热键配置；不以版本字符串单独证明完整构建已加载。

运维 CLI `deploy check` 与启动流程共享 `startup_config`。只有旧的 100 ms 分块和 1.2 s 预览间隔成对出现时，才在内存中转换为 40 ms 和 0.3 s。回执写入和核验共用 20 个非敏感配置字段。缺项、差异或超过 20 秒的回执均无法通过核验。

`guard verify --yes` 要求回执明确空闲，停止前再通过控制管道确认核心仍空闲并核对创建身份。检查异常即停止验证。模拟故障后等待现有守护恢复，验证逻辑不主动启动实例。

文件回放 `local test` 在合并配置后强制关闭热麦、连接预热、云端回退、文字校对和历史写入。普通采集器只接收文件，热麦构造器被阻断，意外初始化会令该条失败。付费文字评测在读取凭证前独立核验项目 TTS 清单及样本，拒绝自定义来源。

界面通过标准输入输出交换 UTF-8 JSON Lines；凭证、SQLite 和网络请求都不进入渲染进程。

## 3. 一次听写的数据流

```
按下热键
  → Hotkey 事件进入 Core 控制队列 (vdict/core.py `Core.hotkey`)
  → Core._start 创建 Session，解析目标窗口/控件 (vdict/core.py `Core._start`)
  → 可选：UIA 异步解析可编辑框 (vdict/service.py `_prepare_focus`)
  → Microphone 采集 16 kHz PCM，写入带序号缓冲 (vdict/audio.py)；mic_warm=true 时改由常驻 WarmMicrophone 注入预滚+live 帧，按键零冷启动
  → message 默认链路：百炼 WebSocket 接收完整 PCM 并回传流式中间结果（intermediate_result_enabled）上屏，本机 SenseVoice + VAD 草稿作首包前/降级回退；其他流式模型直接显示云端增量结果

松开热键
  → Core._stop 停麦、检查最短时长，进入 processing (vdict/core.py)
  → 本机草稿收尾并清理订阅/解码器；message 云端发送 finish-task 并以百炼返回文本为准；local-http 把内存 WAV 认证发送到回环服务
  → 本地不可用或结构异常时，若允许回退则用完整内存录音请求云端一次；取消不回退
  → 快速模式直接使用原文；整理/校对模式调用文本模型，再由确定性门控逐项判定数字、专名与结构并选稿 (vdict/core.py `_recognize`、vdict/gating.py `evaluate`)
  → 门控决定、候选、选稿来源与模型原始输出随会话落盘；云端真实请求摘要（model_request）、中间结果时序/计数与预览来源链路（first_preview_source/first_local_draft_ms/first_cloud_preview_ms/cloud_superseded_draft_ms）以内存计数收集、会话结束统一落盘，供链路日志只读投影 (vdict/trace.py `view`)
  → 投递：焦点校验 → 完整快照可用则剪贴板事务 + Ctrl+V；无法完整备份则保持剪贴板原样并走 Unicode 输入 (vdict/service.py `_deliver`)
  → History.put 写入会话，call 写入调用记录 (vdict/storage.py `History.put`)
  → complete 事件回到界面
```

## 4. 模块职责

单独空格的长按模式由 `Hotkey` 的 Windows 消息线程通过 `WM_TIMER` 计时；不占用 `RegisterHotKey`。达到 `hotkey_hold_ms` 后只入队一次 start，抬起经 `Core.on_hotkey` 入队 release；短按用带本产品注入标记的虚拟空格键回放，保留输入法选词。等待时继续打字、Esc、焦点变化和卸载会撤销计时，避免迟到的开始事件；运行回执保存 hotkey / trigger / hotkey_hold_ms。`space-hold-v2` 依赖钩子跟踪的 down/up，避免吞掉 keydown 后 `GetAsyncKeyState(Space)` 仍为未按下而错误取消。钩子只替换内存诊断快照；后台线程每 150 ms 检查变化，经既有事件通道更新 `hotkey_diagnostics`，不在键盘回调中写盘。

| 模块 | 职责 | 关键入口 |
|---|---|---|
| `vdict/config.py` | 默认配置、校验、迁移、持久化 | `DEFAULTS`、`Config.save` |
| `vdict/native.py` | 热键钩子、系统预留、剪贴板、目标窗口、单实例 | `Hotkey`、`WinClipboard`、`ClipboardManager`、`SingleInstance` |
| `vdict/audio.py` | 设备枚举、缓冲、重采样、麦克风生命周期；可选常驻热麦与预滚环形缓冲 | `AudioBuffer`、`Converter`、`Microphone`、`WarmMicrophone`、`WarmMicHandle` |
| `vdict/providers.py` | 百炼 WebSocket/HTTP、本机 Qwen3-ASR HTTP、原生流式驱动、协议、重连、整理与校对 | `Providers.stream`、`Providers.local_stream`、`Providers.local_first`、`Providers.local`、`Providers.sync`、`Providers.organize`、`Providers.repair_text` |
| `vdict/core.py` | 会话状态机、超时、预览、投递编排 | `Session`、`Core._start/_stop/_recognize/_finish` |
| `vdict/uia.py` | Windows UIA 输入框发现、选择与聚焦 | `choose`、`UiaBridge` |
| `vdict/service.py` | 核心进程、IPC 动作、投递策略 | `Service.request` |
| `vdict/control.py` | 会话控制命名管道：服务端线程与 CLI 客户端，仅当前用户 DACL | `ControlServer`、`request`、`pipe_name`、`dispatch` |
| `vdict/storage.py` | DPAPI/环境变量凭证、SQLite 历史与用量 | `KeyStore`、`History` |
| `vdict/local_stream.py` | 本机原生流式识别：sherpa-onnx SenseVoice 解码 + silero VAD 切段，未闭合句子定时重解码为预览 | `LocalStreamEngine`、`SenseVoiceBackend`、`QwenRefiner`、`refinement_issue` |
| `vdict/gating.py` | 确定性、可检视的候选文本门控（数字等值、专名、结构）；不判定一般语义 | `evaluate`、`numeric_mentions`、`chinese_integer` |
| `vdict/text_repair.py` | 固定快照的保守文本校对提示与参数，产品与离线语料评估共用 | `system_message`、`RepairError` |
| `vdict/trace.py` | 历史会话的只读链路投影；透传云端真实请求摘要、中间结果时序/计数与预览来源链路；不拼造历史未记录的请求 | `view`、`active_view`、`summary` |
| `vdict/costs.py` | 版本化价格估算；预留与回执不等于账单 | `estimate`、`reservation`、`pricing` |
| `vdict/accounting.py` | 只读调用表，按北京时间/模型汇总并导出无正文费用快照 | `build_report` |
| `vdict/runtime_status.py` | 绑定操作系统进程创建身份的非敏感运行回执 | `write_receipt`、`verified_receipt`、`process_birth` |
| `vdict/operations.py` | CLI 对桌面进程树与本机回环 ASR 服务的后台管理 | `app_command` |
| `vdict/vocab.py` | 百炼定制热词词表（speech-biasing）创建/更新/查询/删除 | `create`、`update`、`find`、`delete` |
| `vdict/hotword_post.py` | 热词保守后置修正：拉丁词形近修复 + 中文别名精确替换 | 基准与产品定稿共用 |
| `vdict/sounddevice_compat.py` | sounddevice 0.5.x 录音路径回调 `finished_callback` 兼容补丁 | 导入即生效 |
| `desktop/main.cjs` | Electron 窗口、托盘、语音条、核心子进程 | `create`、`createHud`、`startCore` |
| `desktop/hud.html` | 录音电平、预览与状态 | — |

## 5. IPC 协议

- 版本：`PROTOCOL = 1`（`vdict/service.py` 的 `PROTOCOL`）。
- 传输：stdin/stdout，一行一个 JSON；日志只走 stderr。
- 请求：

```json
{"protocol": 1, "id": "req-1", "action": "status", "args": {}}
```

- 响应：

```json
{"protocol": 1, "id": "req-1", "ok": true, "result": {}}
```

- 事件：带 `seq` 与 `type`，如 `preview`、`level`、`result`、`delivery`、`complete`、`error`、`hotkey_warning`。
- 主要动作：`status`、`start`、`stop`、`cancel`、`config.get`、`config.set`、`hotkey.install`、`devices`、`uia.info`、`history.list/get/organize/audio/delete`、`trace.list/trace.get/trace.receiver`、`usage`、`key.available/set/forget/import_legacy`、`shutdown`。`trace.list/get` 只读查询；`trace.receiver` 为窗口内试录区记录限定范围接收观测，可能更新会话，不属于只读查询。CLI `trace list/get/gate` 仍全部只读，不录音、不投递、不调用云端。
- Electron 内部 `core:restart` 只重启已退出的 Python 子进程，随后通过现有协议验证 `status` 并安装热键；它不是 Python IPC 动作。页面试录先聚焦窗口内输入区，再发 `start`，投递仍由 Python 核心按原有目标校验完成。

协议是产品的内部契约，不是公开 API；新增动作需要同时更新 Electron 调用方与门禁场景。

### 5.1 会话控制通道（CLI → 运行中核心）

核心 stdin 由 Electron 独占，CLI 无法复用 stdio。`vdict/control.py` 提供并存的命名管道通道：

- 管道名：`\\.\pipe\SpeakMore-ctl-<sha256(normcase(abspath(数据目录)))[:16]>`，随 `VOICEDICT_DATA_DIR` 隔离，大小写不敏感稳定。
- 安全：显式 DACL（SDDL `D:(A;;GA;;;<当前用户 SID>)`）仅允许当前用户；`PIPE_REJECT_REMOTE_CLIENTS` 拒绝远程客户端；单实例、消息边界按行 JSON（`protocol=1`），请求上限 1 MB。
- 动作白名单：`status/start/stop/cancel/history.delete/history.organize`，由 `dispatch` 校验后转发 `Service.request`；不暴露配置、凭证或其他历史接口。历史变更在管道和核心都要求确认与唯一目标，`sm session start` 在 CLI 侧要求 `--yes`（麦克风采集）。
- 生命周期：`Service.run()` 启动守护线程，`Service.close()` 通过事件 + `CancelIoEx` 干净退出；通道创建失败不影响听写主流程。客户端 `request()` 在管道不存在时明确报“没有正在运行的实例”，忙时等待，响应用定时器取消实现超时。
- 历史变更成功后核心发出无正文的 `history-changed`，Electron 转发既有事件，桌面刷新历史/用量并释放旧录音 URL；Web 预览仍无到 Python 的接口。

历史变更业务集中在 `vdict/history_ops.py`，供桌面 IPC、控制管道和离线 CLI 共用。核心在读取存储前取得单实例占位；CLI 若取得占位则持有到离线操作结束，否则只走控制管道，失败不回退。默认目录保持旧占位名，自定义目录使用路径哈希，避免不同测试/部署数据互相干扰。CLI 离线打开存储不清理保留期；产品启动默认清理行为不变。

删除在存储锁内检查活动会话、执行并校验本地一致性备份、提交指定范围删除，再同步缓存及录音；录音部分失败如实返回。Core 创建活动会话也使用该锁，避免清空检查与录音开始竞争。整理使用独立操作的 HTTP 客户端和配置快照，释放存储锁后调用模型；用量严格提交，正文以原数据库修订值执行条件 UPDATE，冲突不插入或覆盖。成功提交后才发布缓存，删除标记阻止迟到的旧快照写回。备份含正文和待删录音，不自动发布或清理。

## 6. 存储

数据库：`%LOCALAPPDATA%\Voicedict\history.sqlite3`，WAL 模式，`secure_delete=ON`。

| 表 | 字段 | 内容 |
|---|---|---|
| `sessions` | `id`, `created`, `data` | 原文、成品、状态、错误、每次尝试的时间戳、模型、音频秒数、连接复用 |
| `calls` | `id`, `session_id`, `created`, `data` | 模型、类型、状态、耗时、用量、估算费用；不含正文、音频或凭证 |

- 默认保留 30 天；启动时按 `history_days` 清理。
- 音频默认不保存；开启 `retain_failed_audio` 后，仅失败/超时会话写入 `recovery-audio/`，最长 7 天。
- 恢复音频文件名必须匹配 32 位十六进制会话 ID（`vdict/storage.py` `History.recovery_audio_path`）。

### 松手与录音结束

按住热键的 release 以键盘钩子时间为起点。达到最短录音要求后，核心发 `key_released` 通知 HUD 冻结最后一帧并按 `hud_hide_delay_ms` 从松手计时隐藏（默认 150 ms，不因后续 `released` 重新计时），保留音频订阅，按 `mic_tail_ms` 启动本会话专属定时器。定时器只向控制队列提交带会话 ID 的结束消息，不阻塞 Esc。结束时间受原录音上限约束，缓冲区同时限制可新增的样本量。热麦按队列标记排空最后一批转换帧。停采后发 `released`，之后定稿和投递沿用原有保护。补录计入从物理松手起算的总耗时。

补录不占用识别收尾超时。显式停止、取消、切换式热键和达到时长上限不会再开一轮补录。切换会话后，旧定时器的 ID 不能结束新会话。

## 7. 关键不变量

1. 同一时刻只有一个活动会话；旧会话的任务不能修改新会话的状态、文本或计时。
2. 投递前必须复核窗口/控件；焦点变化时保留文本，不粘贴。
3. 剪贴板备份不完整时拒绝覆盖；用户复制新内容后放弃延迟恢复。
4. `sm clipboard test` 会改写剪贴板并注入输入，必须显式 `--yes`；它不属于离线 logic 门禁。
5. 服务端响应的 `task_id` 必须与请求一致；不匹配按协议错误处理。
6. 语音条不可激活、鼠标穿透，不能成为投递目标。
7. 凭证只存在于 DPAPI 文件、进程环境或注册表；不进入日志、历史、IPC 输出或渲染进程。
8. 门禁结果只来自冻结快照，快照哈希与执行字节一致。
9. 常驻热麦（`mic_warm`，默认关闭）的预滚音频仅存内存环形缓冲，只有按键 attach 会话时才进入会话缓冲并可能上传/落盘；不按键绝不持久化。开启即麦克风常开（占用指示灯常亮），属须用户明确接受的隐私边界变化。

## 8. 依赖与平台

- Python 3.11+；运行依赖见 `requirements.txt`：numpy、sounddevice、soxr、websockets、httpx、comtypes、sherpa-onnx、sherpa-onnx-core。
- `sherpa-onnx==1.13.8` 与 `sherpa-onnx-core==1.13.8` 必须成对安装，否则缺少 `onnxruntime.dll`，本机原生流式引擎无法初始化。
- Electron 44、React 18、TypeScript 5、Vite 7；版本锁定在 `desktop/package-lock.json`。
- 仅支持 Windows x64；UIA、剪贴板、热键和 DPAPI 都依赖 Win32。
