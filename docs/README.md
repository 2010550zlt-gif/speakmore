# SpeakMore 文档中心

当前源码版本为 **1.0.0**（2026-12-16），修复了 CLI 文件回放隔离、部署核验和证据校验，并保留实时预览和后台恢复。详见 [能力说明](CAPABILITIES.md)。

上一版 0.2.4 见 发布说明（本地资料，未上传）。

本机历史恢复与高清图标修复见 修复报告（本地资料，未上传），版本仍为 0.2.4。

本目录承载稳定文档；按日期命名的一次性报告在 [history/](history/)（本地资料，未上传），作为历史证据只追加、不重写。本项目按 [MIT License](../LICENSE) 开源，开源范围与使用说明见 [README](../README.md)；本副本的源码发布记录见 [1.0.0 正式版源码发布说明](history/RELEASE-SOURCE-1.0.0-20261221.md)。

查功能先运行 `python sm.py capabilities`，再用 `--topic` 展开。详见 [CLI 速查](CLI.md) 和 [SpeakMore 操作 Skill](../.agents/skills/speakmore/SKILL.md)。

## 项目一览（30 秒）

SpeakMore 是面向 Windows 的快捷键听写工具：按住 `Ctrl+Shift+V` 说话，松开后把可用文本投递到录音开始时的输入控件。默认使用 `qwen-audio-3.1-asr-flash-message`；录音中由本机 SenseVoice 草稿和云端中间结果接力预览，松手后预览框默认保留约 150 ms，同时补录约 200 ms 尾音，再由百炼返回完整定稿。界面是 Electron + React/TypeScript，录音、识别、热键、剪贴板与本地数据只由 Python 核心进程负责；配置与历史位于 `%LOCALAPPDATA%\Voicedict`。

- 默认识别链路为云端 `qwen-audio-3.1-asr-flash-message`：WebSocket 持续发送完整录音，松手后返回唯一投递定稿；SenseVoice + VAD 并行提供本机草稿，句末闭合后固化。草稿不可用时仍继续百炼识别，云端调用可能产生费用。
- 验证体系四层门禁 logic / synthetic / device / human；当前 1.0.0 logic 预期 392 项（产品测试 95 项、CLI 108 项、历史变更 29 项、部署 10 项、恢复与图标 8 项）。后台状态用 `sm guard status --app PATH --json` 手动核验。结论以最新源码匹配报告为准。
- 支持把快捷键配置为长按空格：400 ms 后开始录音、松开投递，短按保留空格输入；可通过 `sm config` 调整 `hotkey_hold_ms`（200–2000 ms），重启后生效。
- `sm docs contract --json` 直接导出版本、源码默认值、测试数量与命令/动作；`sm docs check` 校验 CLI 文档契约及引用。用户配置和运行回执不等于源码默认值。
- `local-http` 引擎仍可切到本机整段 Qwen3-ASR（本机 OpenAI 兼容回环端点，默认 `http://127.0.0.1:8080/v1/chat/completions`，部署目录由 `--server-root` 指定），失败时按设置回退云端；真人连续长语音与打包仍待验收。

## 快速了解路径

| 目的 | 入口 |
|---|---|
| 项目全貌与能力边界 | 本文件 → [CORE-CAPABILITIES.md](CORE-CAPABILITIES.md) → [CAPABILITIES.md](CAPABILITIES.md) |
| 某个能力怎么实现 | [CAPABILITIES.md](CAPABILITIES.md) 各表格的"实现入口"列（指向 vdict/ 源码的模块与符号名） |
| 进程拓扑、IPC、存储 | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 跑回归 / 验收 | `python sm.py gate logic`（详见 [VERIFICATION.md](VERIFICATION.md)） |
| 排查识别慢、空结果、门控回退、投递失败 | `python sm.py trace list/get --json` + 桌面「链路日志」页，再查 [OPERATIONS.md](OPERATIONS.md) / `sm history` / `sm evidence` |
| 查看 Qwen Message 用量明细 | 桌面「用量与耗时」页顶部独立小面板；按本地最多 500 条调用回执汇总 Token 和费用估算，明细时间戳按最新在前 |
| 麦克风故障 | [OPERATIONS.md](OPERATIONS.md) 第 5 节 + `sm mic` / `miccheck.py` |
| 查某个结论的数据来源 | history/（本地资料，未上传） 对应日期的报告 |
| 打包、看板、凭证、升级 | [OPERATIONS.md](OPERATIONS.md) |
| 还有什么没做完 | [ROADMAP.md](ROADMAP.md) |

## 目录结构

```
speakmore/
├── sm.py                # 开发与运维统一 CLI 入口（不进产品运行时）
├── config.example.json  # 配置字段示例（不自动加载；运行时配置在 %LOCALAPPDATA%\Voicedict）
├── LICENSE              # MIT 许可证
├── THIRD_PARTY_NOTICES.md  # 第三方依赖与可选模型许可说明
├── core_entry.py        # Python 核心进程入口（由 Electron 启动）
├── voicedict.py         # 旧原型入口，仅存档
├── requirements.txt         # 产品运行依赖（含成对安装的 sherpa-onnx / sherpa-onnx-core）
├── requirements-build.txt   # 打包依赖（PyInstaller、electron-builder 运行时）
├── voicedict-core.spec      # PyInstaller 打包输入（定义核心冻结哪些模块与原生库）
├── vdict/               # 产品核心库：会话状态机、音频、识别、门控、链路日志、投递、UIA、存储
├── desktop/             # Electron 壳：主窗口、语音条 HUD、链路日志面板、托盘、打包配置
├── validation/          # 四层门禁、测试套件、证据运行目录、预算台账与价目
├── reports/             # 识别与延迟看板的构建脚本及导出
├── bench/               # 基准测试产物（jsonl 与原始响应，作为证据留盘）
├── docs/                # 稳定文档（本目录）+ history/ 历史报告
├── scratch/             # 实验与调试产物，不构成验收证据
├── build/ dist/         # 打包中间产物（已忽略，不进入版本记录）
├── .agents/skills/      # 日常操作技能 speakmore
├── .qoder/skills/       # 项目内代理技能 speakmore-ops
├── .github/workflows/   # GitHub Actions 离线门禁 CI
├── miccheck.py          # 独立麦克风自检（设备、电平、削波、频谱、可选 ASR）
├── bench_realtime.py    # 实时识别延迟基准
├── bench_warm.py        # 连接复用 / 预热延迟基准
├── bench_asr_http.py    # HTTP 一次性 / 异步转写基准（含 filetrans）
├── bench_local.py       # 本地 ASR（模型默认位于数据目录 models/）40 条语料基准；语料需自备
├── rescore.py           # 按参考稿输出原始 / 归一 CER 与失败率
└── build-windows.ps1    # 打包入口（PyInstaller + electron-builder + SHA-256）
```

`validation/` 存在两代证据位置：根目录下的 `validation/20261017-*` … `validation/20261101-corpus` 属旧原型批次（语料、原始采集与一次性探针输出），`validation/runs/<id>/` 属当前四层门禁体系。**验收结论只认 `validation/runs`**，旧目录留盘供分析、不复用、不移动。`validation/` 根目录的脚本分为三类（门禁内 suite、门禁外采集/判定工具、可丢弃调试脚本），逐份登记见 history/PROJECT-AUDIT-20261031.md（本地资料，未上传）。

## 稳定文档

| 文档 | 用途 |
|---|---|
| [README](../README.md) | 产品简介、开发运行、打包、回归入口 |
| [能力清单](CAPABILITIES.md) | 全部能力、代码入口、证据、未落地边界；能力变更先改这里 |
| [核心能力地图](CORE-CAPABILITIES.md) | 端到端核心工作流、用户可执行任务、操作入口与边界 |
| [架构说明](ARCHITECTURE.md) | 进程/线程拓扑、数据流、IPC、存储与不变量 |
| [CLI 参考](CLI.md) | `sm` 命令、退出码、JSON 输出与安全约束 |
| [验证体系](VERIFICATION.md) | 四层门禁、证据契约、指标口径与当前基线 |
| [运维手册](OPERATIONS.md) | 开发运行、静默常驻、凭证、麦克风、打包、看板、排障 |
| [路线图](ROADMAP.md) | 未完成项、优先级与验收标准 |

## 源码发布

[1.0.0 正式版源码发布说明](history/RELEASE-SOURCE-1.0.0-20261221.md)。本副本不附带私人历史、音频语料和运行证据。

## 最近更新

| 日期 | 报告 | 类型 | 内容 |
|---|---|---|---|
| 2026-11-09 | HISTORY-ICON-REPAIR-20261109.md（本地资料，未上传） | 修复 | 损坏历史库恢复、数据库健康告警与应急保全、高清图标 |
| 2026-11-08 | RELEASE-0.2.4-20261108.md（本地资料，未上传） | 正式版 | 0.2.4 标准安装器与便携包、长按空格、实时草稿、安装入口及自动守护 |
| 2026-11-08 | DEPLOYMENT-REPAIR-20261108.md（本地资料，未上传） | 修复 | 统一系统安装、桌面/开始菜单、真实登录项与守护目标，验证长按空格运行回执及桌面/核心故障恢复 |
| 2026-11-07 | CLI-HISTORY-MUTATION-REPAIR-20261107.md（本地资料，未上传） | 修复 | 历史变更范围、自动备份、运行核心缓存一致性与严格提交，新增 29 项隔离回归 |
| 2026-11-07 | REALTIME-DRAFT-PREVIEW-20261107.md（本地资料，未上传） | 功能 | message 模型本机实时草稿、句段固化、百炼整段定稿与离线验证 |

## CLI 入口：sm.py

配置与后台管理优先使用 CLI：`sm config get/set` 覆盖全部产品配置字段；`sm polish off/on/status` 控制远端文字校对，默认关闭、低延迟原文；加 `--app PATH [--elevated]` 可核实空闲后重启并验证。`sm local configure --engine local-http --model Qwen3-ASR-1.7B-Q8_0` 切换本地引擎；`sm local server-start/server-status/server-stop` 管理已有 Qwen 部署；`sm app status/stop/restart --app PATH` 管理后台桌面进程，管理员实例加 `--elevated`。CLI 仅配置写盘后需重启，运行状态不可由配置文件代替；面板校对开关对下一次听写直接生效。

`python sm.py` 是所有开发与运维操作的统一入口，零新增依赖，从项目根目录运行；完整语义、示例与退出码见 [CLI.md](CLI.md)。

| 类别 | 命令 |
|---|---|
| 安装与守护 | `deploy install/check/launch`（统一安装路径及 Windows 入口）、`guard status --app PATH`（只读）、`guard verify --app PATH --target desktop\|core --yes`（授权故障恢复验证） |
| 配置与后台 | `config get/set`、`polish off/on/status [--app PATH] [--elevated]`、`app status/stop/restart --app PATH`、`local server-start/server-status/server-stop` |
| 自检与状态 | `status`、`doctor`、`version`、`hotkey check [--pid PID] --json`（只读进程令牌诊断）、`clipboard check/owner-check --json`、`clipboard test --yes --json`（受控窗口，有副作用） |
| 链路日志 | `trace list/get/stats/gate [--json]`（只读，不录音、不投递、不调云端） |
| 门禁与证据 | `gate logic`（别名 `test`）、`gate <layer> --evidence <dir>`、`evidence [--strict] [--history]`、`docs check/contract [--json]` |
| 数据与看板 | `report`、`history list/review/usage/costs/check/diagnose/backup/recover/audio`、`history delete/organize --yes`（显式变更）、`export`、`budget` |
| 凭证 | `key status/set/forget/import-legacy`、`key verify --yes`（set 只走文件/stdin，永不回显） |
| 热词 | `hotwords status`、`hotwords sync --yes`（同步会调用云端） |
| 基准与诊断 | `bench realtime/warm --yes`、`bench http [--yes]`（无 --yes 仅计划）、`bench local --model ID`、`bench compare-local`、`mic [--save] [--asr]`、`rescore` |
| 运行中实例 | `session status/start/stop/cancel`（命名管道仅当前用户；start 采集麦克风需 `--yes`）、`uia info`（只读探针） |
| 本地接入 | `local test [--limit N] [--corpus PATH] [--set KEY=JSON]`、`local live [--seconds 20] [--file WAV]`（这两项禁用云端）；`local configure`、`local ui-check`、`local launch --app PATH [--elevated] [--background]`（启动真实产品，网络行为遵守产品配置；elevated 需用户确认 UAC） |
| 文本校对评估 | `polish-test --input REPORT --yes`、`polish-eval --input REPORT --yes`（真实百炼文本请求，按预算预留） |
| 打包 | `build [--offline] [--output DIR] [--checksums-only]`（仅构建/哈希，不安装或发布） |

关键约束：退出码 `0` 通过 / `1` 失败 / `2` 用法、环境或证据问题；`bench realtime/warm/http` 必须显式 `--yes` 且每个请求前做预算预留（`bench http` 无 `--yes` 仅显示计划）；`clipboard test` 会临时改写剪贴板并注入受控窗口，必须显式 `--yes` 且事先取得同意；`mic --asr` 必须同时 `--save`；`history` 查询/保全系列只读，`delete/organize` 需 `--yes`，库损坏时先 `check`/`diagnose`/`backup` 再 `recover`，禁止删库重建。

## 项目 Skill

日常使用 [speakmore](../.agents/skills/speakmore/SKILL.md) 查询识别路径、调节尾音、诊断延迟或核实安装。工程开发与验证使用以下操作规程。

### speakmore-ops

位置：`.qoder/skills/speakmore-ops/SKILL.md`。

这是写给代理（和新人）的项目操作手册：在本项目做验证、排障、看板、历史库保全或付费基准之前先读它。内容按工作流组织——维护 CLI 契约、验证产品改动、诊断延迟/识别、诊断麦克风、重建看板、历史库健康与付费基准——并附带硬规则（证据必须可追溯、四层门禁不得混用、TTS 不等于真人、付费与发布必须显式确认、不删改用户历史等）。

分工：skill 回答“什么时候跑哪个 `sm` 命令、结果怎么解读、哪些事不能做”；命令本身的参数、退出码与输出契约以 [CLI.md](CLI.md) 为准。能力清单、桌面热键状态、门禁语义或默认链路变化时，需同步更新该 skill。

## 历史报告（docs/history/）

按日期命名的一次性报告，只追加新批次、不重写结论；旧报告中的链接与文件位置以当时为准。

| 日期 | 文件 | 类型 | 内容 |
|---|---|---|---|
| 2026-11-09 | HISTORY-ICON-REPAIR-20261109.md（本地资料，未上传） | 修复 | 恢复 180 条会话、108 条调用及新安装包验证入口 |
| 2026-11-08 | RELEASE-0.2.4-20261108.md（本地资料，未上传） | 正式版 | 版本、产物、部署与封版证据入口 |
| 2026-11-08 | DEPLOYMENT-REPAIR-20261108.md（本地资料，未上传） | 修复 | 安装文件哈希、Windows 实际入口、长按空格运行态及守护恢复 |
| 2026-11-07 | CLI-HISTORY-MUTATION-REPAIR-20261107.md（本地资料，未上传） | 修复 | 指定变更不清理无关历史，核心统一变更、自动备份、写入失败回执与并发保护 |
| 2026-11-07 | WEEKLY-DICTATION-REVIEW-20261107.md（本地资料，未上传） | 一周观察 | 103条会话与10次周内文字校对的证据边界、修复后投递慢尾、保真风险及未部署提示候选 |
| 2026-11-03 | FUN-ASR-COSTS-20261103.md（本地资料，未上传） | 费用核算 | 真实 5 日听写量、Fun-ASR 回执费用、月参考与元数据本地归档 CLI |
| 2026-11-03 | PARAFORMER-8K-TRIAL-20261103.md（本地资料，未上传） | 模型试用 | 百炼 Paraformer 8k 收费核实、16→8 kHz 流式适配、3次云端文件回放与客户端切换证据 |
| 2026-10-31 | PROJECT-AUDIT-20261031.md（本地资料，未上传） | 审计 | 项目构造解读、26 个 CLI 命令全量盘点、文档漂移清单与处置、validation/scratch 归档分类、Git 记录方案与未验证边界 |
| 2026-11-05 | RELEASE-0.2.3-20261105.md（本地资料，未上传） | 封版 | 0.2.3 默认 qwen-audio-3.1-asr-flash-message、267项离线回归入口、独立安装包及未验收边界 |
| 2026-10-31 | RELEASE-0.2.2-20261031.md（本地资料，未上传） | 封版 | 0.2.2 源码与标签、258项离线回归入口、独立安装包及发布范围 |
| 2026-10-31 | STREAM-EMPTY-RETEST-20261031.md（本地资料，未上传） | 现场复测 | 持续环境人声三轮均有定稿、44次预览、零采集丢失，修复版管理员后台启用回执 |
| 2026-10-31 | STREAM-EMPTY-RECOVERY-20261031.md（本地资料，未上传） | 识别排障 | 连续三轮空结果、环境音复现、VAD 诊断、本地有界恢复及无有效人声提示 |
| 2026-10-31 | CLIPBOARD-OWNER-LATENCY-20261031.md（本地资料，未上传） | 延迟修复 | 11:24真实日志的5秒投递阻塞、旧所有者消息超时、独立消息线程及只读响应诊断 |
| 2026-10-31 | REMOTE-POLISH-SWITCH-20261031.md（本地资料，未上传） | 远端开关 | 面板与 CLI 统一校对开关、低延迟原文、运行配置回执与7项离线回归 |
| 2026-10-31 | LOG-PANEL-GATING-20261031.md（本地资料，未上传） | 链路日志与门控 | 36条三批回顾、10条投递摘要一致性、数字等值策略、本地日志面板和隐私边界 |
| 2026-10-31 | OUTPUT-DELIVERY-CHAIN-20261031.md（本地资料，未上传） | 输出链路修复 | 截图数字等价误回退根因、26条三批历史复查、候选/保护/选稿/投递日志与离线回归 |
| 2026-10-31 | HUMAN-READALONG-REPAIR-20261031.md（本地资料，未上传） | 真人朗读观察 | 十条实际会话：1处明确错字修复、漏改与引号缺陷、完整投递时序及只读详情CLI |
| 2026-10-31 | TEXT-REPAIR-TRIAL-20261031.md（本地资料，未上传） | 试用 | 冻结 minimal 提示接入 SenseVoice + 固定 Qwen，原文回退、日志与运行配置回执 |
| 2026-10-31 | PROMPT-EVAL-QWEN37-20261031.md（本地资料，未上传） | 提示词评测 | 三版提示交错对照、28条保留集与12条重复：76次真实请求，误改、延迟和输出不稳定性 |
| 2026-10-31 | SENSEVOICE-QWEN-TEXT-REPAIR-20261031.md（本地资料，未上传） | 实测 | SenseVoice + 固定 Qwen 3.7 Flash 文本纠错：40 条 TTS、CER、流式延迟与误改，60 次真实文本请求 |
| 2026-10-30 | STREAMING-ASR-RESEARCH-20261030.md（本地资料，未上传） | 选型研究 | Qoder 会话最终实测、36 条真实历史、既有 TTS 基准与豆包/腾讯/Zipformer/Paraformer 流式候选及现价 |
| 2026-10-30 | COMPACT-QWEN-HUD-20261030.md（本地资料，未上传） | 体验 | 整段识别隐藏悬浮文字框，保留紧凑录音状态；按引擎自动恢复实时预览 |
| 2026-10-30 | CLI-BACKGROUND-QWEN-20261030.md（本地资料，未上传） | 运维 | 全配置与后台管理 CLI，Qwen 1.7B 试用、文件回放与麦克风提示复述问题，197 项 logic 入口 |
| 2026-10-30 | GITHUB-V0.2.1-20261030.md（本地资料，未上传） | 同步 | 当前源码 v0.2.1 GitHub 同步范围、离线回归与发布构建入口 |
| 2026-10-30 | ELEVATED-BACKGROUND-20261030.md（本地资料，未上传） | 运维 | 按用户要求管理员后台启动 0.2.1，两核心令牌 high/elevated 已确认，保留主程序令牌拒绝访问结果 |
| 2026-10-30 | TERMINAL-HOTKEY-DIAGNOSIS-20261030.md（本地资料，未上传） | 排障 | 终端为 high/管理员、SpeakMore 为 medium/普通权限；新增只读进程权限诊断入口 |
| 2026-10-30 | RELEASE-0.2.1-20261030.md（本地资料，未上传） | 打包 | 0.2.1 核心与桌面版本同步，安装/便携包入口及启动与验证方式 |
| 2026-10-30 | CLIPBOARD-COMPAT-ACTIVATION-20261030.md（本地资料，未上传） | 启用 | 新本地包已运行且服务连接；最终受控 Windows 输入与剪贴板保全证据，187 项逻辑门禁入口 |
| 2026-10-30 | CORE-CAPABILITY-AUDIT-20261030.md（本地资料，未上传） | 审计 | 能力拆解、CLI 副作用校准、文档一致性与 187 项 logic 结果 |
| 2026-10-30 | CLIPBOARD-COMPAT-REPAIR-20261030.md（本地资料，未上传） | 修复 | 特殊格式无法备份时保留剪贴板并用 Unicode 输入；修复自动补充格式导致恢复误跳过，附真实窗口证据 |
| 2026-10-30 | CLIPBOARD-READ-FAILURE-20261030.md（本地资料，未上传） | 诊断 | 普通文本可读、EnterpriseDataProtectionId 无数据句柄导致全格式备份中止；不是已证实的权限缺失 |
| 2026-10-30 | LOCAL-LIVE-OPTIMIZATION-20261030.md（本地资料，未上传） | 实测优化 | 新鲜环境语音、中文约束、VAD 余音、后台本地复核与保护、原生流式离线回退验证 |
| 2026-10-30 | HOTKEY-SERVICE-INCIDENT-20261030.md（本地资料，未上传） | 事件 | `Ctrl+Shift+V` 热键服务中断：旧安装核心因新配置字段启动即退出，定位、恢复与打包补漏 |
| 2026-10-28 | LOCAL-FIRST-VALIDATION-20261028.md（本地资料，未上传） | 自动化 | 本地 40 条真实服务回放、26 项离线回退回归；未调用真实云端 |
| 2026-10-17 | WINDOWS-SPEAKMORE-ASSESSMENT.md（本地资料，未上传） | 评估 | 参照项目、能力差距与路线选择 |
| 2026-10-17 | TEST-REPORT.md（本地资料，未上传） | 测试 | 原型阶段的模型、注入与成本实测 |
| 2026-10-17 | OPTIMIZATION-RECOMMENDATIONS-20261017.md（本地资料，未上传） | 建议 | 外部优化建议与逐项核对 |
| 2026-10-17 | OPTIMIZATION-PLAN-20261017.md（本地资料，未上传） | 计划 | 合并后的 v2 执行计划 |
| 2026-10-17 | VALIDATION-REPORT-20261017.md（本地资料，未上传） | 报告 | 首轮真实验证与限制 |
| 2026-10-17 | VALIDATION-P0-20261017.md（本地资料，未上传） | 报告 | P0 生命周期与可靠修复证据 |
| 2026-10-18 | VALIDATION-P0C-20261018.md（本地资料，未上传） | 报告 | P0-C 取消、重试、投递与后台验收 |
| 2026-10-20 | TEST-DIRECTION-AUDIT-20261020.md（本地资料，未上传） | 审计 | 测试方向与判据审计 |
| 2026-10-20 | SPEAKMORE-REPAIR-STATUS-20261020.md（本地资料，未上传） | 状态 | 修复实施状态与后续顺序 |
| 2026-10-20 | HOTKEY-REPEAT-REPAIR-20261020.md（本地资料，未上传） | 修复 | `Ctrl+Shift+V` 长按重复粘贴根因与修复 |
| 2026-10-20 | REAL-VALIDATION-20261020.md（本地资料，未上传） | 报告 | 真实验证、效果/性能基线与阻断项 |
| 2026-10-20 | [CAPABILITIES 快照](CAPABILITIES.md) | 清单 | 能力清单自 2026-10-20 起持续维护，已升级为稳定文档 |
| 2026-10-20 | CLI-SKILL-AVAILABILITY-AUDIT-20261020.md（本地资料，未上传） | 审查 | CLI/SKILL 可用性、数据库故障、退出码与证据来源 |
| 2026-10-20 | CLI-SKILL-OPTIMIZATION-20261020.md（本地资料，未上传） | 优化 | 审查问题逐条处理、28 项 CLI 门禁与 87 项逻辑基线 |
| 2026-10-20 | CLI-SKILL-OPTIMIZATION-R2-20261020.md（本地资料，未上传） | 优化 | 会话库损坏根因实验、预算台账、证据来源绑定与 101 项逻辑基线 |
| 2026-10-20 | CLI-SKILL-OPTIMIZATION-R3-20261020.md（本地资料，未上传） | 优化 | “Python-CFI error” 根因、device 层转 PASS、104 项逻辑基线 |
| 2026-10-20 | LOCAL-ASR-SELECTION-20261020.md（本地资料，未上传） | 选型 | 本地 ASR 选型与接入设计（当时未实测） |
| 2026-10-21 | ASR-API-COMPARISON-20261021.md（本地资料，未上传） | 对比 | 云端 ASR 模型横向对比、filetrans 无 OSS 适配与价目 |
| 2026-10-21 | OPTIMIZATION-REPORT-20261021.md（本地资料，未上传） | 分析 | 真实 history 副本分析：瓶颈在慢尾与投递，不在中位 ASR |
| 2026-10-23 | OPTIMIZATION-20261023.md（本地资料，未上传） | 优化 | 默认链路切回 fun（速度优先）；提前投递与热键预热被数据否决 |
| 2026-10-23 | LOCAL-ASR-DEPLOYMENT-20261023.md（本地资料，未上传） | 部署 | 本地 ASR 实测部署：SenseVoice 更快、Qwen3-ASR-0.6B 更准；产品未接入 |

## 文档约定

1. 稳定文档使用主题名（如 `ARCHITECTURE.md`），放在 `docs/` 顶层；历史报告使用 `TYPE-YYYYMMDD.md`，写入 `docs/history/` 并在上表登记。
2. 新证据写入新报告，不覆盖旧报告；被推翻的结论在新报告中标注旧结论及原因。
3. 能力变化先改 [能力清单](CAPABILITIES.md)，再同步稳定文档、[README](../README.md) 和 Skill；命令/默认值/版本/计数变化须审查并同步 [CLI 契约](CLI.md#8-可校验的核心契约)。全部编辑后依次运行 `docs check`、`gate logic`、`evidence --json`。
4. 稳定文档中的文件引用写相对项目根的路径，改完运行 `python sm.py docs check`（`docs/history/` 为冻结证据，不纳入检查）。
5. 验收数字必须能追溯到 `validation/runs/<运行编号>/report.json`；不得用目标值代替实测值。

> 结构变更记录：2026-10-25 将根目录 20 份按日期报告移入 `docs/history/`，`CAPABILITIES-20261020.md` 更名为 `docs/CAPABILITIES.md`（内容持续维护，非冻结）。历史运行快照（`validation/runs/*/snapshot/`）仍保留当时的原位置副本，不受影响。
