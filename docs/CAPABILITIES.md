# SpeakMore 项目能力清单

## 从任务查命令

在仓库根目录运行 `python sm.py capabilities`。按任务列出命令、只读起点和授权边界，`--topic latency --json` 仅返回延迟排查。命令与动作来自 CLI 解析器，入口本身不读取用户配置、历史、设备或凭证。人工操作见 [CLI 速查](CLI.md)，代理可用 [SpeakMore Skill](../.agents/skills/speakmore/SKILL.md)。

## 1.0.0 · CLI 隔离与核验（2026-12-16）

- 热词状态查询不执行配置迁移。快捷键补丁保留未指定字段。历史和链路列表按需查询会话，单条链路按 ID 查找，统计按时间窗读取。导出及应用回执使用新文件，拒绝覆盖。
- `local test` 只接文件，强制关闭并拦截常驻热麦，拒绝覆盖隔离开关。自定义语料只能本地回放。付费校对测试只接受与项目 TTS 清单、参考稿和音频指纹一致的回放，`polish-test` 上限 40 条。
- `local configure --no-cloud-fallback` 同时切换为 `quick`，关闭远端文字校对。未指定此开关时保留原校对模式。配置回执给出实际保存值，重启后再核对运行回执。
- `deploy check` 比对运行回执覆盖的全部配置项。`guard verify` 在停止进程前要求近期空闲回执及实时控制通道确认空闲。`evidence --strict` 要求四层齐全、最新报告均 PASS、退出码为整数 0、源码明确匹配且无损坏报告。

## 0.2.5 常驻修复（2026-12-15）

关闭主窗口或收起到托盘保持热键可用。确认“完全退出”或执行 `app stop` 后，登录、守护和定时巡检都尊重停止标记，直到手动打开或明确要求重启。系统结束会话、意外退出与升级分别记录。上次退出若没有明确证据，只报告异常中断或原因未知。

经授权用 `guard enable --app PATH --yes` 注册当前用户的 Windows 每分钟巡检，或将旧版直接启动 PowerShell 的任务原位迁移到无控制台启动器。仅检查统一安装版，登录自启关闭、存在停止标记、桌面、核心或守护仍在时均不拉起。双进程丢失时限频静默恢复，沿用原热麦和联网设置。用 `guard status` 查启动方式和最近结果，用 `guard disable --app PATH --yes` 移除巡检。普通安装不新建任务。

## 0.2.5 正式版 · 实时预览与常驻恢复（2026-12-14）
Message 在后台预载本机模型，首轮目标 300 ms，云端接管后仅保留分段识别。云端失败时通过质量检查的本机候选仅供手动复制。安装仅恢复升级前运行且身份可核实的客户端。健康统计见 trace stats，设备、真人和 72 小时指标仍需实测。

## 当前基线与维护入口（2026-11-16）

当前产品源码版本为 **1.0.0**。默认 `engine=stream`、`stream_model=qwen-audio-3.1-asr-flash-message`、`mode=quick`；SenseVoice + VAD 并行生成仅供预览的本机草稿，message 模型仍接收完整录音并独占最终投递稿。原生 SenseVoice 和 HTTP Qwen 仍可作为独立本地引擎，默认本地复核关闭、失败云端回退开启。源码默认文字模型为 `qwen-flash`、超时 2 秒；固定 Qwen 3.7 minimal 校对是可选试用配置。源码默认值、工作区配置、用户已保存配置和实际运行回执不得混用。

GitHub 源码发布副本保留产品源码、离线测试、构建定义、品牌资源和通用文档；本机历史、录音、调用回执、预算账本、凭证、安装产物与含私人内容的历史报告保留在本地。未提供的旧证据不得当作当前验证结果，参见 [1.0.0 源码发布说明](history/RELEASE-SOURCE-1.0.0-20261221.md)。

`sm docs contract --json` 只读导出核心/桌面/lockfile 版本、关键默认值、logic 各套件项数及完整命令/动作清单；不读取用户配置、历史、凭证或设备。`sm docs check` 校验 [CLI.md](CLI.md) 中的机器可读契约及文档引用，漂移退出 1。message 云端流式上屏（+2）、常驻热麦极致模式（+6）与全链路只读跟踪（产品 +3、链路 +2）共新增 13 项回归，当前 logic 预期 **392** 项（产品 95 项、CLI 108 项、历史变更 29 项、部署 10 项、恢复与图标 8 项）。任意文字说明和所有选项仍需人工对照，检查不能证明现场能力。

维护顺序：能力清单 → 核心地图/架构/CLI/Skill → `docs check` → `gate logic` → `evidence --json`。历史报告不改写；下文带日期的更新描述当时状态，**不能据旧条目的“默认”覆盖本节当前基线**。当前结论以新报告与源码匹配为准，详见 [VERIFICATION.md](VERIFICATION.md)。

## 安装入口一致性（2026-11-08）

链路数据沿用 `%LOCALAPPDATA%/Voicedict/history.sqlite3`，不随安装版本新建。损坏状态须在运行回执和界面明确显示，并将后续已启用历史的会话保全到本机应急文件；禁止将数据库不可用显示为正常空列表。`sm history recover --out NEW --from-export FILE` 在新文件中合并可读表、非空闲叶页和已确认的历史详情导出，保留来源并报告缺失；不补造旧链路字段。`history restore --from FILE --yes` 仅在核心离线且完整备份成功后激活已验证恢复库，原库及 WAL/SHM 保留。

高清图标采用程序绘制的 1024 px 母图和分别渲染的 16/20/24/32/40/48/64/128/256 px ICO，窗口、托盘和快捷方式使用同一品牌资源；构建前自动生成，可用 `sm build --icons-only` 单独更新。

0.2.4 正式版以 `本地文件：desktop/release/SpeakMore-0.2.4` 为独立构建目录，界面显示 `v0.2.4 正式版`，核心、Electron 与 lockfile 的机器版本保持 `0.2.4`。安装器、便携版和 SHA-256 清单使用标准版本命名；具体发布内容与验证边界见 正式版说明（本地资料，未上传）。正式版称谓不代表尚未采集的物理键、真人或重登验收已通过。

`sm guard verify --app PATH --target desktop|core --yes` 在安装一致且核心空闲时模拟指定进程故障，按创建身份停止目标，等待最多 60 秒，核验新核心出生身份、守护及已加载热键。它不主动启动产品，恢复必须由现有守护完成；会中断进程，需授权。不等于物理键/麦克风验收。

`sm deploy install --package-dir DIR` 校验构建 SHA-256 清单，保全旧安装程序目录，再调用 NSIS 安装到 `%LOCALAPPDATA%/Programs/SpeakMore`，统一桌面/开始菜单快捷方式与当前用户登录项。安装会停止现有 SpeakMore，需用户授权；不改听写配置或历史。`sm deploy launch --entry desktop|start-menu|login` 从真实 Windows 入口启动并核验运行回执。`sm deploy check` 只读交叉核对直接注册表、Windows StdRegProv、快捷方式、安装文件哈希、守护目标和长按空格回执；读数不一致必须失败，不能把 WMI 读数当陈旧缓存。构建目录不等于系统安装版；守护绑定安装路径，主动停止后不复活。

## CLI 能力补齐（2026-11-07）

历史管理修复：`history delete/organize` 在核心运行时由同一核心处理并同步缓存，离线时持有核心单实例占位且禁止打开存储时自动清理；旧核心或通道异常拒绝操作，不回退直写。删除先自动一致性备份，再仅删除指定范围；严格提交失败、并发冲突和录音清理部分失败均返回非零。整理通过门控后只更新仍存在且未改变的记录；真实调用即使被门控拦截仍保留用量。成功变更发出无正文的 `history-changed` 事件，桌面刷新无需重启。新增 29 项离线历史变更回归；证据入口见 历史管理修复报告（本地资料，未上传）。

对照 IPC 动作与桌面 UI 审计后，把此前仅有界面入口的能力补入 `sm` 契约（顶层命令 27 → 29）：

- `sm history audio --session-id ID --out FILE`：只读导出失败保留音频到指定新文件，拒绝覆盖。`sm history delete (--session-id ID|--all) --yes`：完整性检查和自动一致性备份成功后删除指定范围。`sm history organize --session-id ID --yes`：付费云端重整理；门控 block 不改正文，实际调用记账；严格更新既有记录。两项变更运行中由核心同步缓存并刷新桌面，离线不清理其他过期数据；整理属产品调用不走 bench 预算。
- `sm key set (--file PATH|--stdin)` / `forget --yes` / `import-legacy`：复用 `KeyStore` 的 DPAPI 存储；密钥只走文件/stdin、永不回显、不接受命令行参数；旧配置从 `~/.bailian/config.json` 导入。
- `sm uia info`：只读 UIA 探针，不触碰剪贴板、不注入输入。
- `sm session status|start|stop|cancel`：核心命名管道控制通道（`vdict/control.py`）与 Electron 独占的 stdio 并存；管道名随数据目录隔离，DACL 仅当前用户；会话四项动作之外，仅新增需确认的 `history.delete/history.organize`；`start` 启动麦克风采集必须 `--yes`。
- `sm bench http/local/compare-local`：包装 `bench_asr_http.py`（无 `--yes` 仅计划模式）、`bench_local.py`（纯本地，需隔离 venv 解释器）与 `validation/compare_local.py`（离线对照）。

有意不暴露：`trace.receiver`（CLI 无法产生可信渲染端事件）；`hotkey.install`/`autostart` 已由 `config set` + 重启/启动同步覆盖；device/human 采集脚本保留独立（gate 只判定不采集）；一次性研究脚本不入契约。详见 [CLI.md](CLI.md) 第 7 节。

## 常驻热麦极致模式（2026-11-16）

针对"按下热键一刹那即采集、说话前 ~100ms 音频不丢"的极致体验需求，新增可选常驻热麦：`mic_warm=true` 时核心启动即打开麦克风流并持续运行，转换后的音频进入一段**仅存内存、bounded 的预滚环形缓冲**（`mic_preroll_ms`，默认 150ms，范围 0–500）。按下热键时会话缓冲即时接到 live 流，并先注入预滚帧，设备打开耗时彻底移出按键 critical path；松手时先把释放前已入队的尾帧排入会话缓冲再结束（不丢尾音），常驻流继续运行供下次预滚。

**隐私边界（相对默认模式的明显变化，须用户明确接受）**：麦克风硬件持续占用，Windows 麦克风占用指示灯常亮；环境音持续进入内存环形缓冲，但**只有按下热键 attach 会话时音频才进入会话缓冲**，进而才可能按既有配置上传/落盘；不按键绝不保存，环形缓冲从未持久化。预滚会包含按键前极短一段（≤`mic_preroll_ms`）音频，随会话一起处理。默认 `mic_warm=false` 保持原有"仅会话期间采集"边界。

健壮性：热麦不可用（启动打开失败）或流停滞（>2s 无帧）时，自动回退按会话冷启动 `Microphone`（自带设备重扫），听写不中断；空闲看门狗在设备热插拔后重开常驻流。实现入口：`vdict/audio.py` `WarmMicrophone`/`WarmMicHandle`、`vdict/core.py` `_start`、`vdict/config.py` `mic_warm`/`mic_preroll_ms`。离线证据：`validation/test_product.py` `WarmMicrophoneTests`（预滚注入、live 流转、detach 排尾、隐私 bounded、停滞/重复 attach 拒绝、config 校验、Core 默认冷路径与热麦端到端投递）；真人按键丢音/延迟需用户实际说话确认，不构成 device/human 门禁。

## 全链路只读数据跟踪（2026-11-16）

为在不依赖付费基准的前提下分析真实听写延迟与草稿行为，补全会话级链路跟踪。所有新增字段都是**既有回调内的内存计数/时间戳**，落盘仍只发生在会话结束的 `History.put`（早已离开实时热路径），不新增磁盘 I/O、网络调用、锁或线程，不改变按键→采集→预览→投递的时序。

- **云端真实请求**：每次 ASR attempt 记录实际发送的 `run-task` 载荷摘要 `model_request`（`model`、`parameters`、`context_present`）。热词折叠为 `vocabulary_count`、上下文折叠为存在标志，**不含热词正文、上下文正文、凭证或鉴权头**。`trace` 的 `missing.actual_model_request` 改为「文本整理请求或任一 ASR `model_request` 存在」即满足，快速模式不再恒缺。
- **云端流式时序/计数**：`first_result_ms`、`first_intermediate_ms`（锚定 attempt 起点）、`intermediate_count`、`sentence_count`，量化云端中间结果首包与修订次数。
- **预览来源链路**：`core._preview` 按 `preview_source`/`committed_text`/engine 推断来源，记录 `first_preview_source`、`first_local_draft_ms`、`first_cloud_preview_ms`、`cloud_superseded_draft_ms`，区分本机草稿与云端中间结果谁先上屏、云端何时取代草稿。不改云端预览事件契约（仍为纯文本）。
- **投影与回执**：`vdict/trace.py` `view` 透传上述数值字段与受控字符串 `first_preview_source`，attempt 白名单纳入 `model_request` 等并递归过滤敏感键；回执 `cloud_stream_version=message-intermediate-v1`、`chain_trace_version=trace-panel-v4`，config 投影增加 `mic_warm`/`mic_preroll_ms` 便于核实热麦加载。

边界：跟踪只记录已发生事实，不拼造历史未记录的请求；接收端正文仍未回读（`receiver_readback` 保持缺失）。旧会话无新字段时保持未知。实现入口：`vdict/providers.py` `message_request_record`/`_attempt`/`receive`、`vdict/core.py` `_preview`、`vdict/trace.py` `view`、`vdict/runtime_status.py`。离线证据：`validation/test_product.py`（云端请求与中间结果计数、请求记录隐私、核心预览来源链路）、`validation/test_trace.py`（投影 surface 新字段、敏感键过滤、`missing` 判定）。

## 百炼 Paraformer 8 kHz 实时识别

`engine=stream`、`stream_model=paraformer-realtime-8k-v2` 使用百炼电话语音模型。内部采集仍为 16 kHz；发送端按会话有状态重采样到 8 kHz，并在 `finish-task` 前冲刷余音，重试从原音频重新转换。运行回执记录实际流式模型和发送采样率；`sm bench realtime` 同样转换后按实时节奏发送。该模型官方原价为 0.00024 元/秒（2026-11-03 核实），并非永久免费；账户免费额度及有效期以百炼控制台为准。文件回放不能代替真人或物理键投递验收。实现入口：`vdict/audio.py`、`vdict/providers.py`、`vdict/runtime_status.py`、`bench_realtime.py`。

## 云端模型列表（2026-11-05）

设置页「识别方案」除本地方案外提供云端模型：`fun-asr-realtime`（速度优先）、`paraformer-realtime-8k-v2`（电话语音 8k）、`paraformer-realtime-v2`（通用实时 16k）、`qwen-audio-3.1-asr-flash-streaming`（省费流式）、`qwen-audio-3.1-asr-flash-message`（完整音频实时上传、云端流式中间结果上屏、松手后定稿；本机 SenseVoice + VAD 作首包前/降级回退）、`qwen-audio-3.1-asr-flash`（省费整段）、`qwen-audio-3.1-asr-flash-filetrans`（异步转写）。paraformer 系热词走预编译词表（`sm hotwords sync`），千问系走内联 `asr_hotwords`。`qwen-audio-3.1-asr-flash-message` 官方华北2价目为输入 6.0 元/百万 Token、输出 4.5 元/百万 Token（2026-11-05 核实，1 秒音频=25 Token 口径），已入 `validation/pricing.json`；该模型不支持多模态 HTTP 生成端点（实测 400），仅支持 WebSocket/AOQ 接入；`bench_realtime.py` 对 qwen-audio 系自动改用 `vad_model` 参数、开启 `intermediate_result_enabled` 流式中间结果、把 `max_sentence_silence` 接到 `vad_ms`，不下发 `language_hints`。当前可追溯证据包含 payload 分流测试及 1 轮成功的 `bench_realtime` 文件回放（`本地文件：validation/runs/20261105T224539-bench/result.json`），未做真人听写或设备层验收。

## 本地连续会话诊断

`sm local live --rounds N --seconds S` 在同一个 Core 和本地模型实例上连续采集 N 轮新鲜环境音，逐轮保存预览、定稿、音频指标和失败原因，验证常驻模型的会话重置；每轮仍禁止云端、投递、音频落盘及用户历史写入。单轮启动成功不能代替连续会话验证，无参考稿的环境音不作为准确率证据。

原生流式定稿为空或纯标点时，松手后对内存中的原始录音做一次有界本地恢复：按最多15秒分块，低电平块跳过；仅接受 SenseVoice 标为人声且通过原有结构检查的文本。取消、超时或正常定稿不走恢复，不将临时预览冒充定稿。仍无有效文字时显示“未识别人声”并记录 VAD 窗口数、语音窗口数和恢复决定，不再统一报“本地流式识别失败”。音乐/纯伴奏和远场人声仍不保证可转写，模型事件分类也不能证明语义正确。

## 剪贴板所有者消息循环与延迟诊断

剪贴板隐藏所有者窗口在独立线程创建并持续处理 Windows 消息，避免 stdio 主线程阻塞时，后续写入同步通知旧所有者卡住约5秒。窗口在所属线程销毁；保留完整备份、用户新复制序列、焦点/取消和部分输入保护。`sm clipboard owner-check` 只读查询当前所有者与新建隐藏窗口的 WM_NULL 响应，不读正文、不打开/清空/写入剪贴板或注入按键。写入日志另分 empty/set 阶段，不修改远端校对配置。

## 远端大模型校对开关

听写面板和偏好设置提供明确的“远端大模型校对”开关，复用唯一配置 `mode`：关闭为 `quick`（默认，ASR 原文直接进入投递），开启为 `organize`（完整返回、门控后投递）。不增加与 mode 冲突的第二个布尔配置。切换不改识别引擎、固定模型或提示词；本机识别的云端失败回退是独立设置。CLI `sm polish off/on/status` 读写同一配置；只写盘需重启，指定 `--app PATH [--elevated]` 时先验证实例空闲，再重启并核实生效。日志明确记录是否跳过远端校对。当前试用按用户偏好关闭远端文字校对。

## 本地链路日志面板与门控诊断

桌面“链路日志”页通过既有 Electron→Python IPC 只读查询本机历史；不新增公网或回环 HTTP 服务。列表显示最近最多 500 条并标明上限，可搜索更早记录；数据库不可用须明确提示。按会话展示 ASR 实际录入的音频元数据/参数、实际发送的文本模型请求（无鉴权头）、模型原始输出、门控逐项决定、最终选稿和投递层实参。外部目标应用正文未回读时明确显示“未验证”，不把投递发出当作接收成功。旧记录没有的请求/音频信息保持未知，不用当前配置拼成历史请求。CLI 提供 `trace list/get/gate` 同口径入口。数字策略支持等值归一、仅记录变化及严格字面保护；默认等值归一，允许阿拉伯/中文/千分位等相同数值写法，值或顺序变化仍保护。正文沿用历史开关与保留期，用量表不保存请求正文或音频。

## 固定快照保守校对试用

`mode=organize` 且 `polish_model=qwen3.7-flash-2026-07-15` 使用已测 minimal 提示及相同领域背景、temperature=0、256 token、关闭思考与 SSE 参数。SenseVoice 保留录音中的本地预览，松手后仅发送转写文本进行最小纠错，完整返回后再投递。连接池复用；超时、空白、截断或原有数字/专名保护失败时回退原文，取消不投递。该模式不进行一般润色。实现入口：`vdict/text_repair.py`、`vdict/providers.py`、`vdict/core.py`。

历史沿用原有保留策略，增加 `text_processing`（候选、接受/不变/回退及原因）；调用记录包含提示版本/哈希、首 token、完整耗时、用量、结束状态，原文/最终稿及投递耗时继续保存。服务写入不含正文/凭证的启动配置回执，`sm app status` 仅在进程身份匹配时报告已加载配置。256 token 可能截断长句并回退；保护规则不能保证语义正确，真人质量留待日常试用分析。

`sm history list --details --json` 只读返回会话 ID、完整时序、校对候选/接受/回退记录和调用详情；不改变默认列表的简表字段。默认 `release_to_done_ms` 来自第一条识别调用，仅代表该识别阶段；完整投递耗时须查看 `timings.release_to_input_ms`。详情字段按白名单输出，不返回凭证或音频。

输出链路按会话关联：模型 `response_text`（原始流正文）→ 外层空白裁剪后的 `candidate` → 保护校验与具体违反项 → `selected_source/selected_text` → `delivery.input_text` → Service/Clipboard 输入摘要与阶段耗时。调用的 request/response ID、HTTP 状态、结束原因和正文 SHA-256 可与百炼日志对照；用量表只保留无正文元数据。`sm history review --out <新目录> --json` 只读审查历史一致性、分三批复查和当前护栏离线重放，保存本地正文快照；缺失历史字段保持未知，不自动复发远端请求，也不等于接收窗口回读。

## SenseVoice 转写后的百炼文本纠错评估

`python sm.py polish-test --input REPORT --yes [--limit 40] [--context TEXT]` 将本地 `local test` 报告中的 TTS 语料转写发送到固定 `qwen3.7-flash-2026-07-15`，关闭思考、使用 SSE，记录首个正文 token、完整返回、纠错前后 CER 和误改。模型只收到转写和可选领域背景，不收到参考稿或音频；请求前复用预算台账，报告落在独立 `本地文件：validation/runs/` 目录。实现入口：`validation/polish_test.py`、`sm.py`。评估与桌面共用流式传输，桌面试用采用 `polish-eval` 选出的 minimal 版本；TTS 结果不证明真人准确率，文本校正不能恢复音频中完全漏识别的信息。

`python sm.py polish-eval --input REPORT --yes` 在同一 40 条 SenseVoice 转写上交错比较三种提示词，先用预先固定的 12 条开发集选候选，再评估其余 28 条，并重复开发集以观察输出稳定性。最多 76 次真实文本请求，逐条预算预留；先冻结提示、样本划分和选择规则，再保存请求、流式时序、用量、原文及候选。报告分别统计 CER、原本正确句子的误改、数字/否定变化和重复一致性；不据单项 CER 宣称语义全部正确。实现入口：`validation/polish_eval.py`。40 条曾用于前轮实验，保留集不等于独立盲测。

## 按识别引擎调整语音条

松手时保留最后一帧预览，默认约 150 ms 后隐藏语音条（`hud_hide_delay_ms`，0–1000 ms，0 立即隐藏）。按住听写默认继续采集约 200 ms 以保留尾音。两段时间从松手同时起算，收框不阻塞输入。尾音属于本次录音，使用云端引擎时也会随录音发送。用 `mic_tail_ms` 设置 0–500 ms，0 关闭。Esc、显式停止、切换式热键和时长上限不追加等待。短按保护不靠补录凑足时长。后续预览、定稿和成功投递均不重显，失败时仅显示简短提示，正文可在主窗口查看。

悬浮语音条依据每次 `recording` 事件中的引擎与模型判断预览能力：`local` / 普通 `stream` 保留文字预览；message 模型录音时百炼 WebSocket 持续接收完整 PCM 并回传流式中间结果（`intermediate_result_enabled`）上屏，首个云端结果到达前或云端不可用时由并行运行的本机 SenseVoice + VAD 草稿回退（云端激活后本机草稿停止发布以免闪烁），松手后丢弃预览候选并以百炼完整录音定稿投递；本机草稿初始化或解码失败时提示降级但不阻断云端识别。云端 WebSocket 连接仍使用原有预热与复用池。`local-http` / `sync` 隐藏上方文字区，仅显示紧凑的电平与录音状态。实现入口：`vdict/core.py`、`vdict/providers.py`、`vdict/local_stream.py`、`desktop/hud.html`。

## CLI 配置与后台模型管理

`sm config get` 读取全部有效配置；`sm config set --set KEY=JSON` 或 `--file PATCH.json` 复用产品校验器，验证成功后备份并原子写入产品配置，不读取凭证正文或修改历史库。可配置所有产品配置字段；写盘结果明确标记需重启，不能冒充运行实例已加载。`sm local configure --engine local-http --model Qwen3-ASR-1.7B-Q8_0 --no-cloud-fallback` 可直接切换本地引擎。`sm app status/stop/restart --app PATH` 管理指定桌面程序进程树，重启会中断当前会话，须在空闲时执行；管理员实例需要 `--elevated` 并由 Windows UAC 确认。打包桌面版启动后自动运行独立隐藏看门狗，每 5 秒确认桌面进程并在意外退出后静默恢复；核心异常退出时桌面主进程按递增间隔重启核心。完全退出会停止看门狗，自启动开关控制登录项和定时巡检的恢复条件。`sm guard status --app PATH --json` 只读核对看门狗、登录项、桌面/核心身份和热键状态。`sm local server-start/server-status/server-stop` 管理已有本机 Qwen 代理部署（`--server-root` 指定，默认 `~/qwen-asr`），后台启动、健康检查、PID 与日志均可从 CLI 查询；停止仅针对该 CLI 创建且身份匹配的服务进程树，不根据端口杀进程。以上不调用云端。

## 显式管理员后台启动

`sm local launch --app PATH --elevated --background` 通过 Windows `runas` 请求管理员启动，并传 `--silent --resume` 驻留托盘；需要先退出旧实例，UAC 由用户确认。默认启动仍为普通权限，不修改 UAC；打包版启动时创建隐藏看门狗，登录项仍由 `autostart` 控制，之后用 `sm guard status --app PATH --json` 核对。

## 终端热键只读排障

`sm hotkey check --pid PID --json` 读取指定进程与当前诊断进程的 Windows 完整性级别、提升状态及 UIAccess；不读取终端内容、不注册热键、不发送按键、不提权。用于确认管理员终端与普通 SpeakMore 是否处于不同权限级别；令牌不可读时明确报告未知，不据访问失败断言权限等级。

## 桌面快捷键状态

Electron 界面通过核心 `hotkey.install` 结果显示全局快捷键已预留、降级监听或未就绪，并在状态悬浮说明中提供权限诊断入口。Web 预览明确标注不监听全局快捷键、不会连接核心或读取本地数据；预览数据仅用于浏览界面，不代表桌面运行状态。该状态仅反映安装/注册结果，不代表目标应用一定接受输入；跨权限级别投递仍需核对进程令牌并满足 Windows UIPI 限制。

## 2026-10-30 修复版打包

0.2.1 汇集当前本地流式识别与剪贴板兼容修复；核心、桌面包与界面版本同步。通过 `sm build --offline --output desktop/release/SpeakMore-0.2.1` 生成安装包、便携版与 SHA-256 清单，并用 `sm local launch --app PATH` 启动本地构建。打包与启动不代表安装到系统或通过新的真人听写验收。

## 2026-10-30 剪贴板格式兼容修复

全格式备份失败时保持剪贴板不变，通过 Windows SendInput Unicode 事件输入识别文字；焦点、修饰键与取消检查继续生效。普通剪贴板投递仍采用备份→粘贴→恢复。不会跳过无法读取的数据或企业保护标签，不把不完整备份用于覆盖剪贴板。兼容输入与粘贴分别报告 typed_unicode / paste_issued；部分输入或目标变化时停止，不重试整段，识别文字保留。详见 history/CLIPBOARD-COMPAT-REPAIR-20261030.md（本地资料，未上传）。

关闭剪贴板后以本进程仍持有所有权时的提交序列号安排恢复，避免 Windows 自动补充文本格式被误判为新复制；用户后来复制的内容仍受序列号保护。`sm clipboard test --yes` 使用受控窗口验证中文、英文、换行和 emoji，包含富文本/二进制与无句柄延迟格式夹具；该命令会临时改写剪贴板并注入测试输入，必须先取得用户同意。`20261030-clipboard-compat-windows-final/report.json` 两条路径通过且原剪贴板已恢复。该测试不是真人/物理键或四层门禁。

## 2026-10-30 剪贴板诊断

`python sm.py clipboard check --json` 只读检查剪贴板打开、格式枚举、句柄读取及可安全备份状态；报告格式编号、名称、Windows 错误码，不输出剪贴板正文、不清空或写入剪贴板、不注入按键。用于区分访问占用、延迟渲染/格式读取失败与不支持备份格式，不把“无法完整读取剪贴板”直接归因为权限问题。

## 2026-10-30 实时口语优化

本地流式尊重 `language`（默认中文），VAD 按完整 512 样本窗口处理并按绝对位置保留段后余音。提供 `local_refine` 本地 Qwen3-ASR 0.6B 分段复核选项：SenseVoice 先提供预览，Qwen 直接读取该段音频生成定稿，失败或明显异常时保留 SenseVoice。复核不会调用云端，也不把纯文本润色作为识别纠错。实时验证报告保存同段初稿/复核稿及耗时，不据两模型差异推算准确率。后台解码错误与超时会明确上报，禁止以不完整结果冒充正常定稿。

复核默认关闭：不足 1.2 秒的片段跳过，数字、英文词与“不/没/别”计数变化时保留初稿。复核在独立线程进行，避免阻塞后续主模型预览；这些规则只保护部分变化，不代表语义正确。设置页可选语言和试验性复核。本机流式与 HTTP 两条路径均支持 `local_cloud_fallback`：不可用、超时、空白/标点、明显重复或无效标记时，松手后以完整内存音频回退一次云端；取消与关闭回退时不上传。普通错字不会自动触发回退。

90 秒新鲜麦克风采集（`20261030T065820972895Z-local-live`）无溢出、丢块和削波，首条预览距录音开始 3190 ms（未测语音起点），松手→结果 97.9 ms；9 段中 6 段接受复核、2 段被保护规则拦截、1 段过短跳过。未标注参考稿，不能据此宣称准确率提升；参见 history/LOCAL-LIVE-OPTIMIZATION-20261030.md（本地资料，未上传）。本轮没有真实云端调用，也不构成四层中的真人投递门禁。

## 2026-10-30 本机原生流式接入更新

默认识别方案 `local` 改为本机原生流式：麦克风音频持续送入 sherpa-onnx SenseVoice，silero VAD 切分语音段，段结束即定稿、未结束的句子按 `local_interim_interval`（默认 1.2 s）定期重解码为临时预览，因此录音期间就能看到识别文字，松手后收尾并一次投递。本地识别不需要 API Key，调用记录费用记 0；开启云端回退时，失败音频可能上传并产生费用。模型在应用启动时后台预热并常驻复用，避免第一次听写等待加载。

实测（真实 Core + 真实流式引擎，语料按 100 ms 节奏回放）：首条预览文字出现在开口后约 1.3 s，此后每约 1.2 s 追加一次，文字随说话逐步变长（例如“帮我记一下，明天下。”→“帮我记一下明天下午3点和产品组对齐语音输入的验收标准。”）；松手后 150–310 ms 出定稿文本。语料回放 5 条全部 PASS，数字归一后 CER 0%，p50 松手到文本 182 ms。上述为文件回放证据，不等于真人现场验收。

上一版的本机整段 HTTP 路径（本机 Qwen3-ASR-1.7B OpenAI 兼容端点，回环地址见 `local_asr_url`）保留为 `engine=local-http`，其失败回退云端行为不变（`local_cloud_fallback`）。依赖新增 `sherpa-onnx==1.13.8` 与 `sherpa-onnx-core==1.13.8`（必须成对安装，否则缺少 `onnxruntime.dll`），模型目录、VAD 与本地 HTTP 密钥路径由 `local_model_dir`、`local_vad_model`、`local_refine_model_dir`、`local_api_key_file` 配置，默认位于数据目录下的 `models/` 与根目录（模型需自行下载，不随仓库分发）。

`vdict/local_stream.py` 之外的离线证据：`validation/test_product.py` 覆盖临时预览、定稿拼接与 provider 预览；`sm local test` 按实时节奏回放语料并要求录音中出现预览；`sm local live --seconds N` 用真实麦克风打印每次预览与首条预览延迟，`sm local live --file WAV` 用同一路径回放音频文件（麦克风不可用时用）。全部为本机证据，不构成真人、物理键或安装包验收。

打包与可诊断性：`voicedict-core.spec` 与 `build-windows.ps1` 收录 sherpa-onnx 扩展与 `onnxruntime.dll` 等原生库，新打包核心常驻内存约 377 MB（模型在产物内加载），`status` 与 `hotkey.install` 均正常响应。桌面端在核心进程退出时把核心 stderr 原因显示在界面上，不再只有“服务已断开”。2026-10-30 热键服务中断事件的定位与恢复见 history/HOTKEY-SERVICE-INCIDENT-20261030.md（本地资料，未上传）。

## 2026-10-28 本地优先接入更新

默认识别方案改为 `local`（Qwen3-ASR-1.7B-Q8_0）。本地请求失败、超时、空结果、协议异常或明显异常文本时，按 `local_cloud_fallback` 自动用同一段内存音频请求云端 `sync_model`，云端收尾使用独立的 `finish_timeout`；取消不会触发回退。可在设置关闭回退，维持音频完全留在本机。自动质量检查只能发现明显异常，不能判定普通错字或语义准确率。新测试以自动化文件回放和离线故障注入为主，不构成真人、设备或物理键验收；本轮不获准真实云端调用。

本地超时默认 120 秒（连接最多 3 秒），云端回退独立最多 8 秒；检测空文本、纯标点、截断、异常标记、明显重复和不合理长度。`validation/test_local_fallback.py` 的 26 项自动化覆盖 HTTP 故障、取消、同音频回退、单次投递、禁用回退与配置隔离。`sm local test` 的实现为 `validation/local_integration.py`，只访问回环服务。

- 性质：持续维护的能力清单；原名 `CAPABILITIES-20261020.md`，2026-10-25 起更名移入 `docs/`。最近更新：2026-11-06
- 来源任务：`fe053371-fc7b-8443-8e8e-b35ada9cd24c`（「Windows语音输入查找」，172 条消息，2026-10-17 至 2026-10-20）
- 操作入口：核心工作流见 [CORE-CAPABILITIES.md](CORE-CAPABILITIES.md)；开发与运维统一使用 `python sm.py`，命令见 [CLI.md](CLI.md)；文档索引见 [README.md](README.md)；项目内 skill 见 `.qoder/skills/speakmore-ops/SKILL.md`。
- 口径：只记录代码中真实存在、且能给出入口或证据的能力。TTS 合成语料不等于真人语音，合成键不等于物理按键，逻辑门禁通过不等于用户体验验收。

## 1. 能力总览

| 能力域 | 已具备 | 当前状态 |
|---|---|---|
| 听写核心 | 全局热键、流式识别、取消、超时、重试、连接复用、快速/整理双模式 | 已实现；当前本机链路有 logic 和本地回放证据，真人/设备历史报告不匹配当前源码 |
| 识别模型 | 默认云端 `qwen-audio-3.1-asr-flash-message`（本机草稿实时预览，松手后百炼返回最终稿）；可选独立本地 SenseVoice 流式、本地 Qwen 0.6B 复核、整段 Qwen3-ASR、云端 Fun-ASR/千问/Paraformer 流式 | 默认云端调用可能产生费用；本机预览受 SenseVoice/VAD 可用性影响，真人连续语音、物理按键和外部接收端回读仍待验收 |
| 投递与定位 | 剪贴板全格式保护、焦点校验、UIA 自动定位可编辑框 | 已实现，B 站弹幕框/Qoder 输入框实测通过 |
| 桌面产品 | Electron 壳、托盘、静默启动、无焦点语音条、安装包 | 已实现，安装/退出隔离复核待补 |
| 数据与隐私 | SQLite 历史、用量与耗时、DPAPI/环境变量凭证、失败音频可选保留 | 已实现，正文为明文 SQLite |
| 验证门禁 | logic / synthetic / device / human 四层，冻结快照与退出码约定 | 本地链路以 logic 和本地文件回放为证据；其余层为旧版 PASS，未重新采集 |
| 汇报发布 | 单文件看板、JSON/CSV 导出、Qoder Site 发布 | 已迁入本项目并重新构建 |
| 辅助工具 | 麦克风自检、延迟基准、重打分、音频会话扫描 | 可直接运行 |

## 2. 听写核心

| 能力 | 实现入口 | 说明 |
|---|---|---|
| 全局热键 | `vdict/config.py` `DEFAULTS`、`vdict/native.py` `Hotkey` | 源码默认 `Ctrl+Shift+V`；可配置长按空格（`vk=32`，无修饰键，`trigger=hold`），按住 `hotkey_hold_ms`（默认 400 ms）后开始、松开结束；短按补回空格键，组合键不触发。空格等待期间继续打字会先补回空格并取消触发，焦点改变则丢弃待触发操作。`toggle` 按一下开始/结束 |
| Esc 取消 | `vdict/config.py` `DEFAULTS`、`vdict/core.py` `_cancel` | 仅录音/识别/整理中拦截；空闲 Esc 透传；取消不投递 |
| 系统级组合键预留 | `vdict/native.py` `Hotkey._reserve` | `RegisterHotKey` 防长按自动重复泄漏；冲突返回 1409 并上报 |
| 注入键过滤 | `vdict/native.py` `INJECT_TAG`、`Hotkey._handler` | 只忽略带 `INJECT_TAG` 的自身注入，远端桌面和辅助输入仍可触发 |
| 会话生命周期 | `vdict/core.py` `Session`、`Core` | 每次会话独立持有音频、任务、取消信号与计时；旧会话不能改写新会话 |
| 录音与缓冲 | `vdict/audio.py` `AudioBuffer`、`Microphone.start` | 带序号的音频缓冲；默认 16 kHz 单声道，最长 120 秒 |
| 常驻热麦极致模式 | `vdict/audio.py` `WarmMicrophone`、`vdict/core.py` `_start` | 可选 `mic_warm=true`：启动即开流持续运行，按键 attach 注入 `mic_preroll_ms` 预滚（默认 150ms）+ live 帧，消除按键冷启动丢音；松手排尾帧后结束会话缓冲，流继续。麦克风常开（占用灯常亮），预滚仅内存、不按键不落盘；默认关闭，停滞/不可用回退冷启动 |
| 设备选择与重采样 | `vdict/audio.py` `Converter`、`resolve` | `input_device` 支持序号或名称；不支持 16 kHz 时按原生采样率采集后转换 |
| 设备热插拔恢复 | `vdict/audio.py` `refresh_devices`、`Microphone.start` | 打开失败时强制重扫 PortAudio 设备列表并重试一次（2026-10-25 起）；常驻进程启动时设备缺席、之后接入的场景无需重启应用 |
| 流式识别 | `vdict/providers.py` `run_message`、`stream` | WebSocket 边说边发；松手后发 `finish-task` 并收尾 |
| 常驻连接复用 | `vdict/providers.py` `Providers` | 进程启动即建连，空闲 ping 保活；断线重连，失败回退临时建连 |
| 协议校验 | `vdict/providers.py` `event`、`ProtocolError` | 校验 `task_id`、事件类型与 `task-failed`；异常不当作正常结束 |
| 同步回退 | `vdict/providers.py` | `engine=sync` 时改用 `qwen3-asr-flash` |
| 本机原生流式 | `vdict/local_stream.py`、`vdict/providers.py`、`vdict/core.py` | `engine=local`：麦克风音频持续进入 SenseVoice + VAD；按 `local_interim_interval` 定期重解码为预览，松手后收尾并投递。可选后台本地复核，本地费用为 0；开启回退时失败音频可能上传云端 |
| 本地整段 Qwen3-ASR | `vdict/providers.py`、`vdict/core.py` | `engine=local-http`：松手后把内存 WAV 发往受限的本机 `/v1/chat/completions`；从 `local_api_key_file` 读取 Bearer 密钥，不进入配置/日志/历史 |
| 领域上下文与热词 | `vdict/config.py`、`vdict/providers.py`、`vdict/vocab.py` | `asr_context` 随实时和本地任务下发；千问系云模型内联 `asr_hotwords`；fun/paraformer 走预编译词表 |
| 快速模式 | `vdict/core.py` | ASR 原文直接投递，不再调用文本模型 |
| 整理模式 | `vdict/core.py` `_recognize`、`vdict/providers.py` `organize` | 可选整理；超时、空响应或服务错误回退原文 |
| 保真护栏 | `vdict/core.py` | 数字、日期、专名、收件人等变化时回退原文；只放行可严格确定的阿拉伯/中文数字等价写法，记录具体拦截项与最终选稿来源。护栏不能判断全部语义错误 |
| 超时与重试 | `vdict/config.py` `DEFAULTS` | 连接 3 s、就绪 3 s、收尾 8 s、整理默认 2 s（可配置至 8 s）、重试 1 次；录音时限独立为 120 s |
| 断流看门狗 | `vdict/core.py` `_schedule_stall` | 持续收不到音频时结束会话，不静默混入其他设备 |
| 历史与用量 | `vdict/storage.py` `History`、`History.put` | `sessions` 存原文/成品/状态/链路时间戳；`calls` 存模型、耗时、用量 |
| 失败音频恢复 | `vdict/storage.py` `History`（`retain_failed_audio`） | 默认不存音频；开启 `retain_failed_audio` 且会话失败时保留 7 天 |
| 数字等值门控与选稿 | `vdict/gating.py` `evaluate`、`vdict/text_repair.py` | 候选文本与原文按数字等值、专名与策略（等值归一/仅记录/严格）逐项判定，记录违反项与最终选稿来源；策略不改变识别引擎 |
| 链路日志投影 | `vdict/trace.py` `view`、`summary` | 从历史库只读投影单会话的音频元数据、请求、原始输出、门控决定、选稿与投递实参；不新增网络服务、不返回凭证 |
| 启动配置回执 | `vdict/runtime_status.py` `write_receipt`、`verified_receipt` | 服务写入不含正文与凭证的配置回执，`sm app status` 仅在进程身份匹配时报告已加载配置；`hotkey_version=space-hold-v2` 以钩子配对的按下/抬起事件判定长按，不再依赖被拦截空格的异步键状态。`hotkey_diagnostics` 异步记录空格按下/开始/结束计数、最近状态与时间、线程存活，便于区分未捕获、等待、取消与已派发录音事件；派发不等于录音或投递成功 |
| 用量费用估算 | `vdict/costs.py` `estimate`、`reservation` | 按 `validation/pricing.json` 的版本化价格估算每次调用费用，本机识别记 0 |
| 本地费用核算与归档 | `sm history costs`、`vdict/accounting.py`、`desktop/src/main.tsx` | 只读真实调用表，按北京时间、模型与近 1/7/30 天汇总；回执时长和录音推算分列，重试逐次计入。独立「用量与耗时」页的小面板汇总最近最多 500 条 Qwen Message 调用的输入/输出 Token、已知费用与缺失回执；调用明细显示本地时间戳并按最新在前排序；服务端不单列热词 Token。`--out` 导出无正文/音频/凭证的 JSON、CSV 与说明到新目录；仅覆盖尚存历史，不代表账户账单或免费额度 |

默认参数见 `vdict/config.py` `DEFAULTS`：`vad_ms=800`、`blocksize_ms=100`、`max_seconds=120`、`min_seconds=0.35`、`history_days=30`、`auto_focus_input=true`、`require_focus=true`。

## 3. 投递与输入框定位

| 能力 | 实现入口 | 说明 |
|---|---|---|
| 剪贴板全格式备份/恢复 | `vdict/native.py` | 保存 HGLOBAL、位图、增强图元等格式；无法完整备份时拒绝覆盖，保持原样并改用 Unicode 输入 |
| 粘贴注入 | `vdict/native.py` `WinClipboard.paste` | 剪贴板 + `Ctrl+V`，比逐字 `SendKeys` 快约 50 倍 |
| 投递前焦点校验 | `vdict/native.py` `target`、`vdict/service.py` `_same_target` | 记录录音开始时的目标窗口和控件，焦点变化则保留文本不粘贴 |
| UIA 自动定位 | `vdict/uia.py` `choose`、`UiaBridge` | 已聚焦可编辑框 > 上次目标 > 关键词底部候选 > 唯一非搜索候选 |
| 排除规则 | `vdict/uia.py` `_usable` | 排除密码、只读、禁用、离屏、零尺寸和浏览器地址栏 |
| 自动聚焦 | `vdict/service.py` `_prepare_focus` | 会话开始时异步解析（约 60 ms），投递前 `SetFocus` 并用 RuntimeId 复核 |
| 投递状态 | `vdict/core.py` `Session.state` | 区分 `delivered`、`recovered`、超时、失败、取消、录音过短 |
| 投递分段计时 | `vdict/native.py`、`vdict/service.py`、`vdict/core.py` | 投递层接收摘要、阶段耗时和返回状态按会话落盘；模型响应 ID、候选、保护决定、选稿、投递参数可关联查询。投递成功表示已发出输入，不等于目标应用正文回读验证；旧日志缺失字段不可追补 |
| 无焦点语音条 | `desktop/main.cjs` `createHud`、`desktop/hud.html` | 置顶、不可激活、鼠标穿透；单一浅色磨砂胶囊（2026-10-25 定稿），宽度随内容自适应（280–460px）：字幕嵌入条内最多三行、跟随最新识别内容，条内底部状态行（状态点 + 中线对称声浪条 + 状态文字），松手约 150 ms 后隐藏 |

## 4. 桌面产品

| 能力 | 入口 | 说明 |
|---|---|---|
| Python 核心与 IPC | `core_entry.py`、`vdict/service.py` `Service.request` | UTF-8 JSON Lines 请求/事件；核心负责热键、采集、识别、投递、存储 |
| 会话控制通道 | `vdict/control.py` `ControlServer`、`sm session` | 命名管道 `\\.\pipe\SpeakMore-ctl-<数据目录哈希>`，DACL 仅当前用户；白名单为会话四项与需确认的 `history.delete/history.organize`，转发 `Service.request`；与 stdio 并存；`start` 需 `--yes` |
| Electron 主进程 | `desktop/main.cjs` | 管理主窗口、托盘、语音条和 Python 子进程 |
| 静默与托盘 | `desktop/main.cjs` `silentStart`、`create` | `--silent`/`--background` 只驻留托盘；托盘可打开或退出 |
| 单实例 | `desktop/main.cjs` `requestSingleInstanceLock` | 第二实例只唤起已有窗口 |
| 开机自启 | `desktop/main.cjs` `setLoginItemSettings` | 设置开启后以 `--silent` 注册登录项 |
| 渲染界面 | `desktop/src/main.tsx`、`desktop/src/style.css` | Electron / Web 共用浅色响应式界面；桌面端提供窗口内试录区，页面按钮启动时先聚焦该输入区，结束后由核心按既有焦点校验投递；声浪由真实 `level` 事件驱动。历史搜索/状态筛选、分组设置与显式保存、调用明细；删除及云端重新整理前确认。关闭 Node 集成，启用上下文隔离 |
| 服务重连 | `desktop/main.cjs`、`desktop/preload.cjs`、`desktop/src/main.tsx` | 核心退出后拒绝新请求并结束悬挂请求；界面“重新连接”重新启动核心并安装热键，再读取状态、配置和凭证。仅重连当前 Electron 进程，不代表安装包或物理键已验收 |
| Web 预览边界 | `desktop/src/main.tsx` | `http://127.0.0.1:5173/` 无 Electron 桥接时可浏览四个页面及示例设置，不读取本机数据、不保存设置、不录音；不提供浏览器到 Python 的服务接口 |
| 打包 | `build-windows.ps1`、`desktop/package.json` | PyInstaller 单文件核心 + electron-builder；输出 setup/portable 与 SHA-256 清单 |
| 开发运行 | `npm run desktop:dev` | Vite + Electron 开发模式 |

## 5. 数据与隐私

| 能力 | 入口 | 说明 |
|---|---|---|
| 数据目录 | `vdict/config.py` `data_root` | 默认 `%LOCALAPPDATA%\Voicedict`，可用 `VOICEDICT_DATA_DIR` 覆盖 |
| 凭证读取 | `vdict/storage.py` `dpapi`、`user_env`、`KeyStore` | DPAPI > 进程环境变量 > HKCU/HKLM；支持 `DASHSCOPE_API_KEY`、`BAILIAN_API_KEY` |
| 凭证管理 | `sm key set/forget/import-legacy`、`vdict/storage.py` `KeyStore` | `set` 只走 `--file`/`--stdin` 写 DPAPI，永不回显；`forget --yes` 删除存储；`import-legacy` 从 `~/.bailian/config.json` 导入 |
| 历史管理 | `sm history audio/delete/organize`、`vdict/storage.py` `History` | 音频只读导出到指定新文件；删除需 `--yes` 且先完整性检查；重整理付费需 `--yes`，门控 block 不落库 |
| 凭证云端鉴权记录 | `sm.py` `key verify` | 用当前凭证做一次不发音频的握手；结果写入 `%LOCALAPPDATA%\Voicedict\key-verification.json`，`key status` 显示“云端鉴权 accepted（时间）”，不再永远显示未验证 |
| 历史查询 | `vdict/storage.py` `History.list` | 支持按原文/成品/错误关键字过滤，后端已具备 |
| 保留策略 | `vdict/config.py` `DEFAULTS` | 会话默认 30 天；音频默认不存；失败音频最长 7 天 |
| 隐私边界 | `vdict/storage.py` `History` | 正文为明文 SQLite；未实现字段加密 |

## 6. 验证与证据体系

### 6.1 分层门禁

| 层 | 执行内容 | 判定 |
|---|---|---|
| logic | `validation.test_regressions` + `validation.test_product` + `validation.test_cli` + `validation.test_audit` + `validation.test_optimization` + `validation.test_local_fallback` + `validation.test_local_experience` + `validation.test_clipboard_compat` + `validation.test_trace` + `validation.test_polish_switch` + `validation.test_clipboard_owner` + `validation.test_history_mutations` + `validation.test_deployment` + `validation.test_history_recovery` | 当前预期 392 项，按 `sm docs contract --json` 核对各套件数量；以新报告为准 |
| device | 采集矩阵、长录音、立体声下混、无效设备、声学回环 | 判定已有证据；证据不足返回 2，任何必需项失败返回 1 |
| synthetic | 40 条 TTS 语料、整理、静音、三组 50 次性能 | 判定已有云端 + 受控接收端证据 |
| human | 物理键、真人语音、接收端回读 | 判定已有证据；不接受人工填写“已通过” |

入口：`validation/verify.py`（`--layer logic|device|synthetic|human`；非逻辑层 `--evidence <目录>` 必填）。每次运行建立独立快照、`manifest.json` 与结果目录 `validation/runs/<运行编号>`。非逻辑层报告记录 `judgement_mode=evidence-judgement`、证据来源、来源日期、逐文件哈希与产品版本；CLI 会明确打印“证据判定”模式，避免把重新判定误称为新采集。

### 6.2 当前结果

2026-10-28 本地文件回放：40/40 有效结果，归一 CER 1.11%，整句一致 34/40，松手→识别 p50/p95 = 2442/2998 ms，真实云端请求 0。证据：`本地文件：validation/runs/20261027T173442741112Z-local-integration/report.json`。下表非 logic 层为历史云端版本证据，与当前源码不匹配，不能作为本地链路验收；后续效果/性能表亦为旧版云端基线。

| 层 | 结果 | 证据 |
|---|---|---|
| logic | 当前预期 392 项；须重新运行后核实 PASS 与源码匹配，旧 363/357/355/281/280/275/273/267/258 项仅作历史基线 | `sm evidence --json` 查询最新报告；历史：`本地文件：validation/runs/20261106-release-0.2.3-logic/report.json`、`本地文件：validation/runs/20261031-docsync-logic-final/report.json` |
| synthetic | PASS（40 条语料、三组 50 次、静音） | `本地文件：validation/runs/20261020-r7-synthetic/report.json` |
| device | PASS（采集矩阵、长录音、立体声下混、无效设备关闭、真实声学回环 3/3） | `本地文件：validation/runs/20261020-r7-device/report.json` |
| human | PASS（物理键 + 真人语音 + 接收端回读） | `本地文件：validation/runs/20261020-r7-human/report.json` |

### 6.3 效果与性能基线

| 指标 | 结果 |
|---|---|
| 40 条 TTS 语料 | 归一 CER 3.45%，整句一致 77.5%，数字 100%，专名 90%，否定 100%，整理事实保真 100%（40/40） |
| 冷连接 50 次 | 50/50 实收，识别完成 p50/p95 = 155.6/173.0 ms；松手→实收 201.4/360.4 ms |
| 热复用 50 次 | 50/50 实收，156.0/355.7 ms；松手→实收 200.1/436.3 ms |
| 空闲恢复 50 次 | 50/50 实收，155.4/185.1 ms；松手→实收 189.1/387.9 ms |
| 模型对比 | 12/12 完全一致；`fun` 中位 214 ms，`qwen-audio-3.1` 中位 443 ms |
| 2026-10-23 同日探针 | fun 三条件（冷/热/空闲300s）松手→ASR p50 146/153/153 ms、max 348 ms；千问 3.1 流式 521/444/665 ms、max 1.6 s；40 条语料千问 3.1 归一 CER 2.78%；默认恢复速度优先 |
| 采集块 A/B | 100 ms p50 125 ms；50 ms p50 168 ms，保持 100 ms |
| 自动聚焦实机 | 松手→落字 307 ms（前一轮 407 ms） |
| 真实链路抽测 | 10 条 ITN 归一 10/10，9/10 观测到落字，p50 262.3 ms、p95 654.1 ms |

早先 100 次批次的实收 89/99/100/95 仍作为失败历史保留，不用后续 50 次结果覆盖；本轮重采期间的失败批次（`idle-50d`、`warm-50f` 等）同样留盘。费用快照：台账 2276 条、预留 ¥4.709（asr 2.589 / organize 2.12），总额上限 10 元、asr 6 元 / organize 5 元。

### 6.4 主要验证工具

| 工具 | 用途 |
|---|---|
| `validation/test_regressions.py` | 回归测试（20 项） |
| `validation/test_product.py` | 产品行为测试（90 项） |
| `validation/test_cli.py` | CLI、配置与文档契约测试（98 项） |
| `validation/test_history_mutations.py` | 历史变更范围、备份、缓存一致性、严格提交与管道转发（29 项） |
| `validation/test_audit.py` | 审查报告失败复现（4 项） |
| `validation/test_optimization.py` | 实时口语优化回归（7 项） |
| `validation/test_local_fallback.py` | 本地失败云端回退（26 项） |
| `validation/test_local_experience.py` | 本机原生流式体验（28 项） |
| `validation/test_clipboard_compat.py` | 剪贴板格式兼容（13 项） |
| `validation/test_trace.py` | 链路日志投影与数字等值门控（22 项） |
| `validation/test_polish_switch.py` | 远端校对开关与 mode 一致性（7 项） |
| `validation/test_clipboard_owner.py` | 剪贴板所有者消息循环（8 项） |
| `validation/chain_review.py` | `sm history review` 的历史一致性与护栏离线重放 |
| `validation/local_integration.py` | `sm local test` 的回环服务集成回放 |
| `validation/local_live.py` | `sm local live` 的真实麦克风连续会话采集 |
| `validation/clipboard_integration.py` | `sm clipboard test` 的受控窗口剪贴板夹具 |
| `validation/hotkey_diagnostics.py` | `sm hotkey check` 的完整性级别与 UIAccess 只读诊断 |
| `validation/gate_index.py` | 运行目录与门禁报告索引查询 |
| `validation/analyze_usage.py` | 会话库用量、耗时与费用统计 |
| `validation/clipboard_owner.py` | `sm clipboard owner-check` 的剪贴板所有者只读诊断采集 |
| `validation/polish_test.py` | `sm polish-test` 的固定快照文本纠错评估 |
| `validation/polish_eval.py` | `sm polish-eval` 的三版提示词交错对照与保留集评测 |
| `validation/audit_cli.py` | CLI 审查项复现探针 |
| `validation/budget.py` | 付费请求前的预算台账与预留 |
| `validation/db_corruption_lab.py` | 会话库损坏的隔离复现实验 |
| `validation/evidence_gate.py` | device/synthetic/human 层证据判定 |
| `validation/effects_report.py` | TTS 语料 CER、数字/专名/否定与整理保真统计 |
| `validation/real_acceptance.py` | 真实云端识别与延迟批次 |
| `validation/device_speech.py` | 采样率矩阵、长录音、立体声下混、设备失败关闭 |
| `validation/human_probe.py` | 物理键与真人语音证据采集 |
| `validation/core_replay.py` | 真实 Core + 文件喂音集成回放 |
| `validation/real_summary.py` | 真实批次汇总 |
| `validation/sweep_paid.py` | 付费参数扫参 |
| `validation/hold_hotkey.py` | 物理键按住场景探针 |

## 7. 报表与发布

| 能力 | 入口 | 说明 |
|---|---|---|
| 数据汇总 | `reports/speakmore-report/build.py` `sessions`、`evidence_sources`、`build_data` | 读取 `VOICEDICT_DATA_DIR`（或 `--db`）的会话库与 `本地文件：validation/runs` 的 JSON，生成数据快照 |
| 单文件页面 | `reports/speakmore-report/src/index.template.html` | 无 CDN、无外部请求；数据内嵌 |
| 输出 | `<out>/dist/index.html`、`<out>/data.json` | 默认 `reports/speakmore-report`，可用 `--out` 指定 |
| 库隔离 | `reports/speakmore-report/build.py` `main` | 库缺失或损坏返回 2，不回退个人默认库 |
| 页面内容 | KPI、延迟回归、状态分布、批量基准、模型对比、识别质量、采集块 A/B、记录搜索/筛选 | 支持 JSON/CSV 导出、打印/PDF、文本隐私模糊 |
| 站点绑定 | `本地文件：reports/speakmore-report/.SpeakMore 识别与延迟看板.qoder.site` | 原站点部署绑定已随能力迁入 |

生成命令：

```powershell
cd <repo>
python sm.py report
python reports\speakmore-report\build.py --db <会话库> --out <输出目录>
```

## 8. 辅助工具

| 工具 | 用途 | 示例 |
|---|---|---|
| `miccheck.py` | 独立麦克风自检：设备、电平、削波、频谱、可选 ASR | `python miccheck.py -d 1 -s 6` |
| `bench_realtime.py` | 实时识别延迟基准；项目内音频与产品凭证解析 | `python bench_realtime.py` |
| `bench_warm.py` | 连接复用/预热延迟基准；失败任务返回非零 | `python bench_warm.py` |
| `bench_asr_http.py` | 云端 HTTP 一次性/异步转写基准（含 filetrans 无 OSS 适配）；已由 `sm bench http` 包装 | `python sm.py bench http --yes --limit 3` |
| `bench_local.py` | 本地 ASR（sherpa-onnx，模型默认位于数据目录 `models/`，语料需自备）40 条语料基准；已由 `sm bench local` 包装 | `python sm.py bench local --model Qwen3-ASR-1.7B-Q8_0` |
| `validation/compare_local.py` | 本地引擎与云端冻结基线同语料对照；已由 `sm bench compare-local` 包装 | `python sm.py bench compare-local` |
| `rescore.py` | 输出原始/归一 CER、有效数与失败率；“最佳样本”不代表整组 | `python rescore.py` |
| `validation/budget.py` | 请求前预算预留：台账、跨进程锁、价目表；台账跨运行目录聚合去重 | `python -c "from validation.budget import Budget"` |
| `validation/audit_cli.py` | 审查报告失败复现的离线探针（15 条） | `python validation\audit_cli.py` |
| `validation/db_corruption_lab.py` | 会话库损坏来源实验（九个场景） | `python validation\db_corruption_lab.py` |
| `scratch/audio-sessions.ps1` | 列出正在输出/采集音频的进程会话 | `powershell -File scratch\audio-sessions.ps1` |
| `build-windows.ps1` | 重建核心、界面、安装包与哈希清单 | `.\build-windows.ps1` |

## 9. 未落地与已知边界

| 项目 | 状态 | 影响 |
|---|---|---|
| JSONL 按天审计日志 | 未实现 | 崩溃、聚焦目标、投递原因仍只在内存或数据库，无法按天追踪 |
| 历史页搜索框 | 已实现（`desktop/src/main.tsx` → `history.list(query)`） | 按正文/逐字稿/错误查询最近 100 条匹配记录，可按投递状态筛选；每次展示 12 条，支持加载更多 |
| UIA 目标写入历史 | 未实现 | 无法回答“这条投递到了哪个输入框” |
| 真实声学人声回环 | 已通过（device 层，2026-10-20） | TTS 经 MME 数字输出播放、真实麦克风拾音、云端 ASR 回环识别；3/3 句命中，2 句逐字一致，1 句仅“三点/3点”差异（参考覆盖率 96.2%） |
| 安装/退出隔离复核 | 待补 | 安装包已构建，但尚未完成隔离安装与退出回收验收 |
| 真人长语料准确率 | 待补 | 现有准确率是 40 条 TTS 语料的表面指标 |
| 管理员/提权窗口 | 未验证 | 依赖 UIPI 场景与 UAC 人工确认 |
| 正文加密 | 未实现 | 历史文本为明文 SQLite |
| 本机会话库完整性 | 2026-10-20 审查时 `quick_check` 失败；复查已可读（23 会话/23 调用）并已做一致快照保全 | 隔离实验把损坏签名定位到“主库文件被外部覆盖/截断”，产品自身并发写无法复现；覆盖来源仍未查明 |
| 付费请求预算台账 | 已接入基准（`validation/budget.jsonl` + `validation/pricing.json`），并合并去重各运行目录的历史台账 | `sm budget` 显示真实累计预留；限额 asr 6 元 / organize 5 元 / 总额 10 元，organize 上限由 2 元上调到 5 元以便重采证据，最坏情况封顶仍是 10 元；台账只覆盖经 `sm bench` 与验收脚本发起的请求，产品日常听写不计费台账 |
| 云端鉴权验证 | `sm key verify --yes` 已执行并落盘（不发音频、不计费） | 2026-10-20 结果 `accepted`；`key status` 显示“云端鉴权 accepted（时间）”，记录在 `%LOCALAPPDATA%\Voicedict\key-verification.json` |
| 看板站点访问策略 | 历史记录显示曾公开内嵌正文，策略接口当时故障；本次未查询线上状态 | CSS 模糊不等于脱敏；发布前重新核实访问策略，使用受控访问或真正移除正文的产物 |
| 合成键/TTS 证据 | 已标注 | 不能替代物理键与真人语音签字 |
| 本地 ASR 产品接入 | 可选原生流式 SenseVoice + VAD、Qwen 0.6B 复核及 `local-http`；当前产品默认仍为云端 message | 两条本地路径支持可关闭的失败云端回退。本轮只做本地与离线回退，普通错字仍不能可靠判断；连续语音准确率、安装升级与物理键投递验收待补 |
| 投递偶发停顿 | 2026-10-20 一次真人实测出现“识别完成→发起粘贴”之间 5.0 s 空档，后续两次实测为 24 ms / 13 ms，未复现 | 投递已改为逐段计时上报；再次出现时可直接定位到具体阶段 |

## 10. 维护约定

1. 改动产品能力时，同步更新本文件的入口、默认值和边界，不只改 README。
2. 验收结果以 `validation/runs/<运行编号>` 的 `report.json` 为准；旧批次保留，不被新样本覆盖。
3. 新增门禁检查时同步 `validation/verify.py` 的 `EXPECTED_LOGIC_COUNTS`，否则逻辑层会判为 INCOMPLETE。
4. 看板数据更新后重新运行 `build.py`；发布新版本前确认访问策略与隐私模式。

## 附录 A：来源任务使用的代理能力

| 类型 | 实际使用 |
|---|---|
| Skill | `computer-use:computer-use`、`bailian-gen`、`sites:sites-building` |
| 插件 | `sites` |
| MCP | `node-repl`、`qoder_sites`、`playwright`、`github`、`builtin` |
| 原生工具 | Bash、Edit、Read、Write、Grep、Glob、Skill、WebSearch、WebFetch、AskUserQuestion、TaskStop、mcp_list/get/call |

这些是构建过程使用的代理能力，不属于 SpeakMore 运行时依赖；产品运行只依赖第 2–8 节列出的代码与工具。
