# CLI 参考（sm）

`sm.py` 是开发与运维入口，不进入产品运行时（`session` 子命令除外：它通过核心自带的命名管道控制通道操作运行中实例）。配置、模型和后台进程优先通过 CLI 管理，不需要打开桌面设置页。零新增依赖，从项目根目录运行。

```powershell
cd <repo>
python sm.py --help
```

## 按任务查命令

```powershell
python sm.py capabilities
python sm.py capabilities --topic dictation
python sm.py capabilities --topic latency --json
```

七个主题覆盖全部顶层命令。每组给出一个只读起点，展开主题可查注册动作，具体选项用 `python sm.py <命令> --help`。索引只读源码，示例不会自动执行。代理使用 [SpeakMore Skill](../.agents/skills/speakmore/SKILL.md)。

| 主题 | 想解决的问题 | 先运行 |
|---|---|---|
| `health` | 客户端、守护、热键和麦克风正常吗 | `python sm.py deploy check --json` |
| `dictation` | 怎么控制听写和松手补录 | `python sm.py config get --key mic_tail_ms` |
| `latency` | 首字、定稿、投递分别多快 | `python sm.py trace stats --window 24h --json` |
| `models` | 如何区分本机、云端、校对与热词 | `python sm.py config get --key engine` |
| `history` | 使用费用、备份、数据恢复 | `python sm.py history costs --days 7 --json` |
| `evaluation` | 哪项测试通过了、源码是否匹配 | `python sm.py evidence --json` |
| `project` | 版本、默认值、开发与打包 | `python sm.py docs contract --json` |

### 预览框消失时间

松手后保留最后一帧预览，默认约 150 ms 后隐藏。用 `python sm.py config get --key hud_hide_delay_ms` 查询，`python sm.py config set --set hud_hide_delay_ms=150` 调整，范围 0–1000 ms，0 立即隐藏。获准重启后核对 `runtime.config.hud_hide_delay_ms`。显示计时与补录同时开始，不增加投递等待。取消或开始下一条会话时立即清除旧预览。

### 松手后保留尾音

按住听写松手后默认继续采集约 200 ms。尾音随本次音频进入识别，云端模式会一并上传。增加补录时长通常也会增加松手到输入的等待。它独立于起录门槛 `hotkey_hold_ms`、预滚 `mic_preroll_ms`、识别断句 `vad_ms`。取消、显式停止、切换式热键、超短录音和时长上限均不延长。

```powershell
$app = "$env:LOCALAPPDATA\Programs\SpeakMore\SpeakMore.exe"
python sm.py config get --key mic_tail_ms
# 仅在需要修改时执行。范围 0–500 ms，0 关闭补录
python sm.py config set --set mic_tail_ms=200
# 写盘后在获准重启且空闲时重启，再检查 runtime.config.mic_tail_ms
python sm.py app status --app $app --json
```

单条链路 `timings` 中，`mic_tail_requested_ms` 是设置时长，`mic_tail_ms` 是松手至请求停采的实际时间，`mic_tail_audio_ms` 是松手处理后新增 PCM 的时长，可能受分块、设备或录音上限影响。三者不相加。`release_to_input_ms` 已包含补录，未保存的字段保持未知。

## 1. 命令总表

| 命令 | 作用 | 是否访问云端 |
|---|---|---|
| `capabilities [--topic 主题] [--json]` | 列出源码版本、任务、只读示例、命令动作和 Skill 路径。不会连接客户端或打开用户数据 | 否 |
| `trace stats [--window 24h\|7d\|30d] [--db PATH] --json` | 按可用样本汇总 P50、P95、首字超过 1 秒比例、失败原因和保留的健康采样 | 否 |
| `version` | 产品版本与 Python 版本 | 否 |
| `doctor` | 依赖、Node、数据目录、凭证、输入设备、最新门禁 | 否 |
| `status` | 版本、会话数、各层门禁、看板状态 | 否 |
| `config get [--key KEY]` / `config set --file PATCH.json` / `config set --set KEY=JSON ...` | `hotkey` 按子字段合并。`retries` 仅接受整数 0 或 1。配置经校验、备份、原子写入。始终输出 JSON，写盘后需重启 | 否 |
| `polish off\|on\|status [--app PATH] [--elevated] [--json]` | 远端文字校对开关，复用 mode；只写盘需重启，指定 app 时先验证空闲、按需重启并核实运行态；不改变 ASR 引擎及回退 | 本身不调用模型；重启后的产品依配置可能访问 |
| `trace list\|get\|gate [--db PATH] [--session-id ID] [--query TEXT] [--limit N] [--raw RAW --candidate CANDIDATE] [--policy equivalent\|warn\|strict] [--term TEXT ...] [--json]` | 链路日志只读入口：`list` 返回最近会话摘要，`get` 返回单会话的音频元数据、模型请求实参、原始输出、门控逐项决定、选稿与投递实参；`gate` 只用 `--raw`/`--candidate`/`--term` 离线重放数字等值护栏。全部不录音、不投递、不读写剪贴板、不调用云端，正文仅输出到本机终端 | 否 |
| `app status\|stop\|restart --app PATH [--elevated]` | 指定桌面进程树状态、停止与后台重启；停止/重启中断会话，管理员实例需要 UAC | 查询/停止不访问；重启产品依配置可能访问 |
| `guard status --app PATH [--json]` | 只读核验看门狗、自启动项、桌面、核心和热键。另查 `recovery.enabled`、`launch_mode`（windowless、legacy-powershell、absent 或 foreign）、`windowless_ready`、`last_result`、`age_s`、`last_check.decision` 和 `recent_events`。可选巡检单独报告，顶层 ok 只判断现有服务 | 否 |
| `guard enable\|disable --app PATH --yes [--json]` | 授权后在统一安装路径注册或移除当前用户的每分钟巡检。enable 核对安装哈希，生成无控制台启动器并原位迁移匹配的旧任务。disable 移除任务，保留启动器、应用和常规守护。完全退出后须手动打开或经授权执行 `app restart` 才会恢复 | 巡检拉起的产品沿用原热麦与联网配置 |
| `history recover --out NEW_DB [--from-export FILE_OR_PENDING_DIR]` / `history restore --from DB --yes` | recover 只在新库合并可读表、非空闲叶页和已确认详情导出，应急目录自动纳入；非空 WAL 不直接扫描裸页。restore 持离线核心占位，完整保全原库及 sidecars 后激活已验证库，禁止空会话恢复或覆盖源 | 否 |
| `guard verify --app PATH --target desktop\|core --yes [--result-file NEW_FILE]` | 统一安装、回执不足 20 秒且明确空闲、实时通道确认空闲后按创建身份停止目标，最多等待 60 秒验证守护自动恢复、新核心身份及热键；需故障验证授权；自身不启动产品 | 恢复后的产品依配置可能访问 |
| `deploy install\|check\|launch [--package-dir DIR] [--entry desktop\|start-menu\|login] [--result-file NEW_FILE] [--json]` | install 验证构建哈希、保全旧程序、停止现有实例并安装到固定用户目录，统一快捷方式和直接/系统登录项；check 只读核验入口、文件身份、守护与全部 20 个回执配置字段。`config_differences` 列出不符项，`startup_adjustments` 列出旧默认值转换，`receipt_recent` 标识回执是否在 20 秒内；launch 经选定 Windows 入口启动。install/launch 需授权。升级前在运行的实例将静默恢复，可能重新打开已启用的热麦 | 启动或恢复产品依配置可能访问 |
| `local server-start\|server-status\|server-stop [--model 1.7b] [--server-root DIR] [--wait 60]` | 管理已有 Qwen 部署；启动后台代理、查询健康与托管身份、停止 CLI 创建的进程树 | 否，仅本机回环 |
| `gate <layer>` | logic 运行当前工作区测试；其余层判定指定证据目录（不采集新证据，**必填** `--evidence`） | 否 |
| `test` | 等价 `gate logic` | 否 |
| `clipboard check [--json] [--run-dir DIR]` | 只读检查 Windows 剪贴板格式读取与备份可行性；输出格式编号/名称/错误码，不输出正文，不写剪贴板、不注入按键；失败返回 1 | 否 |
| `clipboard owner-check [--json] [--run-dir DIR]` | 只读查询当前所有者和既有产品隐藏窗口的 WM_NULL 响应，创建/销毁独立消息循环窗口作对照；不打开/读写剪贴板，不注入输入；当前所有者权限/超时如实记录，新窗口或序列核验失败返回1 | 否 |
| `hotkey check [--pid PID ...] [--json] [--run-dir DIR]` | 只读查询进程完整性级别、提升状态与 UIAccess；PID 可重复，不读取终端内容、不提权、不注册热键；不可读取令牌时返回 2 并报告未知 | 否 |
| `clipboard test --yes [--json] [--run-dir DIR]` | 真实受控窗口验证普通粘贴与特殊格式 Unicode 输入；会临时改写剪贴板并注入按键；先完整备份，无法备份则停止；测试结束尝试恢复，用户新复制时跳过覆盖；不记录用户正文，不操作历史库 | 否 |
| `local test [--engine local/local-http] [--limit N] [--corpus PATH/corpus.json] [--set KEY=JSON ...] [--run-dir DIR]` | 真实本地 Core + TTS 文件回放，默认当前本地引擎与 `20261019` 语料；`--set` 禁止覆盖 `mic_warm` 等隔离键。强制关闭热麦并拦截设备初始化。自定义语料标记为 `custom_corpus_file`，不可用于付费校对。禁用云端、麦克风、投递与用户历史库；新目录写报告，失败返回 1、参数异常返回 2 | 否，仅本机回环 |
| `local live [--engine local/local-http] [--seconds 1–120] [--rounds 1–10] [--file WAV] [--refine/--no-refine]` | 默认用真实麦克风录音，`--file` 改为实时回放 wav；连续轮次复用同一 Core/模型；保存文字、诊断与源码哈希，不保存音频，不投递，强制禁用云端；HTTP 无实时预览 | 否 |
| `local configure [--engine local/local-http] [--model ID] [--refine/--no-refine] [--cloud-fallback/--no-cloud-fallback]` | 备份并配置本地引擎，未指定 engine 时为 local；显式 `--no-cloud-fallback` 同时设置 `mode=quick`。未指定开关保持原设置。回执含 `mode` 和 `remote_polish_enabled`。重启后生效 | 否 |
| `local ui-check` | 语音条松手隐藏与迟到事件回归、TypeScript 与 Vite 生产构建 | 否 |
| `local launch --app PATH [--elevated] [--background]` | 打开已构建的 SpeakMore.exe，清除 Electron 的 Node 模式环境变量；显式 elevated 使用 runas 请求管理员权限，UAC 由用户确认；background 传 silent 后台驻留；先退出旧实例并核对新进程权限 | 启动的产品依配置可能访问云端 |
| `report [--db PATH] [--out DIR]` | 从会话库与验收产物重建看板；库缺失/损坏时拒绝回退 | 否 |
| `mic` | 无录音选项时只列设备；`--save`/`--asr` 进入录音（默认 5 秒） | 加 `--asr` 时是 |
| `bench realtime\|warm --yes` | 延迟基准；空批次、任务失败、缺结果均返回非零；请求前做预算预留 | 是 |
| `bench http [--model M] [--limit N] [--max-calls N] [--max-cost CNY] [--fresh] [--style input_audio\|audio] [--mode sync\|async] [--out FILE] [--yes]` | 包装 `bench_asr_http.py` 的 HTTP ASR 基准；不带 `--yes` 只显示请求计划（零请求、零费用）；带 `--yes` 转发同意与上限，脚本逐条预留预算 | 带 `--yes` 时是 |
| `bench local --model MODEL [--python EXE] [--threads N] [--limit N] [--corpus PATH] [--out FILE]` | 包装 `bench_local.py` 的纯本地基准；`--python` 指定隔离 venv 解释器（默认探测 `~/asr-local/venv/Scripts/python.exe`，不存在退出 2）；不调云端 | 否 |
| `bench compare-local` | 离线运行 `validation/compare_local.py`，生成 `reports/local-vs-cloud.json`；只读语料与既有结果 | 否 |
| `polish-test --input REPORT --yes [--limit 1–40] [--context TEXT]` | 与 `polish-eval` 共用项目 TTS 清单、参考稿、样本编号和音频 SHA-256 校验。只将通过校验的 SenseVoice 识别文本及指定上下文发送给固定 Qwen 3.7 Flash 快照进行流式纠错；不上传音频或读取用户历史，按预算台账预留 | 是 |
| `polish-eval --input REPORT --yes` | 在完整 40 条回放报告上交错对照三版提示词：12 条开发集选优、28 条保留集验证、12 条重复一致性；最多76次预算预留，只发送文本 | 是 |
| `rescore` | 按参考稿输出原始/归一 CER、有效数与失败率 | 否 |
| `history list\|usage\|check\|diagnose\|backup\|recover` | 只读查询、完整性检查、诊断、SQLite 一致性保全、恢复到新库 | 否 |
| `history audio --session-id ID --out FILE` | 只读导出失败保留音频到用户指定本地文件；拒绝覆盖已有文件；无保留音频退出 2；音频不进日志/报告/看板 | 否 |
| `history delete (--session-id ID \| --all) --yes [--timeout S]` | 自动一致性备份数据库与目标录音，再删除指定会话及调用；运行中交由核心同步缓存，离线不触发保留期清理；损坏/缺失/备份失败拒绝删除；无 `--yes` 退出 2 | 否 |
| `history organize --session-id ID --yes [--timeout S]` | 付费云端重整理；运行中使用已加载配置，由核心更新缓存并通知桌面刷新；离线使用已保存配置；门控 block 不改会话正文，已发生的调用用量保留；写入失败或并发冲突退出 2；属产品调用，不走 bench 预算 | 是 |
| `history review --out DIR --json` | 只读核对模型候选→历史最终稿→已记录投递正文；三批历史回顾及当前护栏离线重放，写入新的本地报告目录（含转写正文）；不复发模型请求 | 否 |
| `history costs [--days 30] [--model MODEL] [--out NEW_DIR] [--json]` | 只读产品调用表，按北京时间自然日、模型、近 1/7/30 天核算；回执费用与缺回执录音推算分列。导出新目录中的 report.json、calls.csv、README.txt，不含正文/音频/凭证；已有目录拒绝覆盖 | 否 |
| `key status\|verify\|set\|forget\|import-legacy` | 凭证三态；`verify --yes` 发起一次最小鉴权握手（不发音频、不计费），结果落盘后 `status` 显示“云端鉴权 accepted（时间）”；`set (--file PATH \| --stdin)` 写入 DPAPI 存储，密钥只走文件/stdin、永不回显、不接受命令行参数；`forget --yes` 删除存储；`import-legacy` 从 `~/.bailian/config.json` 导入，缺失退出 2 | verify 时是 |
| `uia info` | 只读 UIA 探针：检测当前前台控件的文本模式可用性；不触碰剪贴板、不注入输入；非 Windows 退出 2，不可用退出 1 | 否 |
| `session status\|start\|stop\|cancel [--yes] [--timeout S]` | 通过命名管道控制通道操作运行中实例（`status` 只读；`start` 启动麦克风采集，必须 `--yes`；`stop` 结束并投递；`cancel` 丢弃）；无实例/通道不可用退出 2；与 `app status` 的离线回执校验互补 | 否（start 后的产品依配置可能访问云端） |
| `hotwords status\|sync --yes` | 查看热词配置；`sync --yes` 将热词提交到云端预编译词表并保存 vocabulary id | sync 时是 |
| `budget` | 查看请求前预算台账 | 否 |
| `export` | 导出 JSON/CSV，使用高精度时间戳并排他创建新文件 | 否 |
| `evidence [--strict] [--history] [--limit N] [--json]` | 查看各验收层最新证据、源码指纹与历史运行；`--strict` 要求四层均有报告、最新均 PASS、退出码为整数 0、源码明确匹配且无坏报告，任一条件不满足退出 1 | 否 |
| `docs check [--json]` / `docs contract [--json]` | 校验文档链接与核心契约；contract 只读输出源码版本、默认值、套件项数和命令/动作清单 | 否 |
| `build [--offline] [--output DIR] [--checksums-only]` | 重建核心、界面与安装包；offline 复用已有依赖与 Electron，输出使用新的独立目录；checksums-only 仅补全指定已有输出的 SHA-256 清单 | 不调用模型；非 offline 构建可能下载依赖 |

## 2. 常用示例

配置与后台管理（始终输出 JSON）：

```powershell
python sm.py config get --key engine
python sm.py config set --set local_cloud_fallback=false
python sm.py config set --file settings-patch.json
python sm.py config set --set 'hotkey={"ctrl":false,"alt":false,"shift":false,"vk":32}' --set 'trigger="hold"' --set hotkey_hold_ms=400
python sm.py polish off --json
python sm.py polish on --json
python sm.py polish status --app <SpeakMore.exe> --json
python sm.py polish off --app <SpeakMore.exe> --elevated --json
python sm.py local configure --engine local-http --model Qwen3-ASR-1.7B-Q8_0 --no-cloud-fallback
python sm.py local server-start --model 1.7b --wait 60
python sm.py local server-status
python sm.py local server-stop
python sm.py app status --app <SpeakMore.exe>
python sm.py app restart --app <SpeakMore.exe> --elevated
python sm.py guard status --app <SpeakMore.exe> --json
python sm.py deploy install --package-dir <构建目录> --json
python sm.py deploy launch --entry desktop --json
python sm.py deploy check --json
python sm.py build --icons-only
python sm.py local test --engine local-http --limit 1
python sm.py local live --engine local-http --seconds 20
```

`config set` 允许所有产品配置字段，值按 JSON 解析，字符串值须包含 JSON 双引号；复杂补丁优先 `--file`。未知字段、非法类型/值在备份写入前拒绝，未变化不重复备份。配置写盘标记 `runtime_applied=false`；需重启后加载，不把文件状态冒充运行状态。`autostart` 写入配置只影响产品下一次启动的登录项同步。

`python sm.py history list --limit 10 --details --json` 只读查看会话 ID、`timings`、`text_processing`（候选/结果/回退原因）和调用明细，包括校对首 token 与完整耗时；按白名单排除凭证和音频。默认简表的 `release_to_done_ms` 来自首条识别调用，不包括后续校对与投递，完整链路查看 `timings.release_to_input_ms`。旧记录缺失的字段保持空值，不推算补齐。

详细链路还包含模型流原始正文 `response_text`、空白归一方式、调用 ID、保护版本/违反项、选稿来源/正文，以及投递层实参、Service/Clipboard 输入摘要和阶段耗时。request/response ID、HTTP 状态、结束原因、token 数可与远端控制台核对；候选通过护栏后才一次投递。状态 `paste_issued/typed_unicode` 表示输入已发出，不证明目标应用最终正文。`python sm.py history review --out validation/runs/<新目录> --json` 保存只读历史快照与三批审查报告；旧 protected_terms/投递正文/请求 ID 未记录时保持未知。该命令不录音、不访问剪贴板、不调用模型。

`local configure` 未指定引擎时切回 SenseVoice `local`，`--engine local-http` 使用本地 Qwen；未指定复核/回退开关时保留原设置。显式传入 `--no-cloud-fallback` 会同时关闭识别的云端回退和远端文字校对。单独执行 `config set --set local_cloud_fallback=false` 只改变识别回退设置。`local test/live` 使用当前本地引擎，当前配置为云端时自动选 `local`，可用 `--engine` 覆盖；HTTP 模式不要求实时预览。两种测试强制禁用云端与用户历史写入。`live` 访问麦克风需用户授权，文本与计时保存、音频不保存。`local launch` 和 `app restart` 则启动真实产品，后续云端连接、热键注册及数据保留行为取决于产品配置，不能当作隔离测试。

`local live --seconds 30 --rounds 3` 连续采集三轮新鲜环境音并复用常驻模型；每轮 report.json 加一份 series 汇总。任何轮次没有有效定稿仍返回 1。原生本地链路空白/纯标点会在松手后本地分块复核原始上下文，保留低信号、人声事件和结构检查；仍无文字时为 `no_speech`，不自动视为通过。`trace get` / `history list --details` 可查看新记录的 `attempts.local_diagnostics`；旧会话缺失的 VAD 信息不补造。运行回执 `local_stream_version=empty-recovery-v1` 标记本次修复。

后台代理管理复用已有本机 Qwen 代理部署目录（`--server-root` 指定，默认 `~/qwen-asr`），通过创建时间、PID、执行路径校验进程身份；日志和托管记录路径在结果中返回，端口已存在的未托管服务拒绝接管。启动超时输出 pending，随后用 server-status 核对。app stop/restart 会中断会话，空闲时执行；管理员实例通过 --elevated 触发 Windows UAC，CLI 等待结果，错误如实返回。状态查询不会注册热键或读剪贴板。

新核心写入 `%LOCALAPPDATA%/Voicedict/runtime-status.json`（无正文/凭证），`app status` 校验核心 PID 的创建身份及其属于指定 app 的进程树，匹配才返回 `runtime_config_verified=true` 和实际加载配置。旧核心、未启动或身份不可读时为 false；重启命令本身只证明进程已出现，随后用 status 确认。`sm polish off/on` 分别保存 `mode=quick/organize`，保留固定模型与提示；默认 quick 跳过远端校对。无 `--app` 仅写盘，返回 `runtime_applied=false` 和 `restart_required=true`；指定实例须身份验证且空闲才允许写入，按需重启后核实运行配置，仍未匹配则返回非零。`status --app PATH` 只读对照配置文件和实际运行值。`--elevated` 必须搭配 `--app`，系统 UAC 由用户确认。听写页“远端大模型校对”和偏好设置的同名开关写同一个 mode，保存成功后对下一次听写生效，无需重启。关闭只跳过文字校对，不改变独立的云端 ASR/失败回退。历史记录 `remote_polish_enabled=false`、`outcome=skipped`、`reason=remote_polish_disabled`，不伪造模型请求。历史 `text_processing` 和 `attempts` 保存候选、回退、提示版本及首 token/完整耗时；保留期沿用已有配置。

```powershell
# 环境自检
python sm.py doctor

# 汇总当前状态
python sm.py status
python sm.py status --json

# 逻辑门禁（1.0.0 当前预期 392 项：20 回归 + 95 产品 + 108 CLI + 4 审查复现 + 7 优化 + 26 本地回退 + 28 实时体验 + 13 剪贴板兼容 + 29 链路门控 + 7 校对开关 + 8 剪贴板所有者 + 29 历史变更 + 10 部署一致性 + 8 恢复与图标；以最新报告为准，不访问麦克风/剪贴板/云端）
python sm.py gate logic

# 本地真实接入与离线回退（不发起真实云端请求）
python sm.py local test --limit 40
python sm.py local live --seconds 20
python sm.py local live --file validation\20261019-corpus\corpus\audio\clip-03.wav
python sm.py local configure
python sm.py local ui-check

# 指定新的结果目录
python sm.py gate logic --run-dir validation\runs\my-run

# 证据判定：只读已有 JSON，不采集设备、不调用云端、不等待真人
python sm.py gate synthetic --evidence validation\runs\20261020-real

# 重建看板并打开
python sm.py report --open

# 隔离数据目录与显式会话库
$env:VOICEDICT_DATA_DIR = "C:\path\to\isolated-data"
python sm.py report --db C:\path\to\isolated-data\history.sqlite3 --out scratch\report

# 麦克风
python sm.py mic
python sm.py mic -d 1 -s 6
python sm.py mic -d 1 --save validation\runs\mic.wav --asr   # 未给 -s 时录 5 秒

# 历史与数据库
python sm.py history list --limit 20
python sm.py history list --query 会议 --json
python sm.py history usage --json
python sm.py history costs --days 30 --model fun-asr-realtime --json
python sm.py history costs --days 30 --out "$env:LOCALAPPDATA\Voicedict\accounting\20261103-usage-costs"
python sm.py history check --json
python sm.py history diagnose --json          # 只读诊断：journal/page/文件时间
python sm.py history backup --json           # SQLite 一致性快照 + WAL/SHM 取证副本
python sm.py history recover --out scratch\recovered.sqlite3 --json
python sm.py history audio --session-id <id> --out scratch\failed.wav   # 只读导出保留音频，拒绝覆盖
python sm.py history backup --json           # 删除前先保全
python sm.py history delete --session-id <id> --yes
python sm.py history delete --all --yes      # 清空会话与保留音频
python sm.py history organize --session-id <id> --yes   # 付费重整理，门控拦截则不落库
python sm.py export --format both

# 凭证与预算
python sm.py key status --json
python sm.py key set --file secret.txt       # 或 --stdin；密钥永不作为命令行参数、永不回显
python sm.py key import-legacy               # 从 ~/.bailian/config.json 导入
python sm.py key forget --yes
python sm.py key verify --yes                # 发起一次真实握手，不发音频；结果写入 key-verification.json
python sm.py hotwords status
python sm.py hotwords sync --yes             # 云端操作，需要确认
python sm.py budget --json                   # 汇总全部台账（去重）后的真实预留

# 证据与文档
python sm.py evidence --json
python sm.py evidence --strict --history --limit 5
python sm.py docs check

# 付费基准（必须显式确认）
python sm.py bench warm --yes --model qwen-audio-3.1-asr-flash-message --idle 5
python sm.py bench realtime --yes --models qwen-audio-3.1-asr-flash-message --modes stream --rounds 2
python sm.py bench realtime --yes --models paraformer-realtime-8k-v2 --rounds 3
python sm.py bench http                      # 无 --yes：只显示请求计划，零请求零费用
python sm.py bench http --yes --limit 3 --max-calls 3 --max-cost 0.01
python sm.py bench local --model Qwen3-ASR-1.7B-Q8_0 --limit 3   # 纯本地，无需 --yes
python sm.py bench compare-local             # 离线对照，产出 reports/local-vs-cloud.json
python sm.py polish-test --input validation\runs\<local-run>\report.json --limit 10 --yes

# 运行中实例的会话控制（命名管道，仅当前用户）
python sm.py session status
python sm.py session start --yes             # 启动麦克风采集，需事先授权
python sm.py session stop
python sm.py session cancel
python sm.py uia info                        # 只读 UIA 探针

# 打包
python sm.py build
```

费用口径：`costs` 默认含今天的近 30 个北京时间自然日，`windows` 固定另列近 1/7/30 天。优先用服务端 `usage.duration` 或 token 回执按版本化当前价格重算；无回执时仅对已知按秒 ASR 用录音秒数推算，不假定取整规则，未知不记成免费。失败与重试均保留，会话时长去重，调用时长含重试；旧单价估算另存于 `saved_*`。`all_recorded_audio_scenario` 假设窗口内全部模型的会话音频都采用 `--model`（默认 Fun-ASR），与实际调用分开。月参考按已有日历观测天数（含零用量日及未结束的今天）线性外推，不是账单预测。北京 `fun-asr-realtime` 单价为 0.00033 元/秒（2026-11-03 核实官方价目）；免费额度、折扣与实扣未知。客户端已自动记逐次用量，受 `history_days`（当前默认 30）清理及用户删除影响；`--out` 仅执行当次归档，后续需再次运行，多个快照有重叠，不能直接累加。无定时任务、无新增云端调用、无历史库写入。

## 3. 链路日志

百炼 8 kHz 试用：`sm config set --set engine=\"stream\" --set stream_model=\"paraformer-realtime-8k-v2\"` 写盘后需重启客户端。内部采集保持 16 kHz，发送前按模型转换为 8 kHz；`sm app status` 的运行回执包含 `config.stream_model`、`stream_sample_rate` 和 `cloud_stream_version`。`bench realtime` 同样转换音频，逐次结果含发送采样率、PCM 字节数与归一 CER。该模型非永久免费，官方原价 0.00024 元/秒，免费额度取决于账户；真实调用仍须取得同意并传 `--yes`。

链路日志诊断（全部离线 / 只读；正文仅输出到本机终端）：

```powershell
python sm.py trace stats --window 24h --json  # 也支持 7d、30d，按可用样本汇总 P50/P95
python sm.py trace list --limit 20 --json
python sm.py clipboard owner-check --json
python sm.py trace get --session-id <id> --json
python sm.py trace gate --raw '100种' --candidate '一百种' --policy equivalent --json
python sm.py config get --key numeric_guard --json
```

`trace list/get` 可用 `--db PATH` 指定 SQLite，使用只读连接；`get` 按 ID 读取，`stats` 仅查窗口内会话，两者和 `list` 均跳过调用表。`list --limit` 必须为正数，上限为 500，与桌面链路页一致。历史未保存的请求、ASR 参数、门控检查和接收正文均显示缺失。`trace gate` 仅重放本地规则，支持 `--term TEXT`（可重复），不调用模型；退出 0 表示评估完成，是否拦截见 `decision`。`--policy equivalent|warn|strict` 默认等值比较；配置字段 `numeric_guard` 同名枚举，`warn` 仅记录数字变化，仍校验结构与术语。

`clipboard owner-check` 每个窗口只发送最长200毫秒的无操作 WM_NULL，不发送剪贴板销毁消息；`existing_product_windows` 可和 `app status` 的 `clipboard_owner_window` 对照。Windows错误1460表示探测超时，错误5等权限问题不能当作同一根因。运行回执 `clipboard_owner_version=owner-pump-v1` 表示独立所有者消息循环；响应正常不等于已测投递耗时。新会话 `delivery.write_phases` 是 write 总阶段内的 empty/set 子耗时，不能重复累加。

长按空格排障用 `sm app status --app PATH --json` 读取 `runtime.hotkey_diagnostics`：`space_down_count` 为捕获的空格按下次数，`start_count/release_count` 为开始/结束事件派发次数；`state` 为最近状态（如 `waiting_for_hold`、`short_tap`、`recording_started`、`recording_released`、`focus_changed`、`modifiers_changed`、`session_active`、`timer_failed`），`last_event_at` 为 Unix 秒时间戳，`thread_alive` 表示钩子线程是否存活。计数随热键重装/进程重启清零，不含正文，不写入用户历史；150 ms 采样可能跳过中间状态，累计计数保留。`space-hold-v2` 标记已修复被拦截空格的异步键状态误判；ready 或 start 计数不等于真实录音/识别成功，需结合 `sm trace` 核对会话。

桌面“链路日志”复用 stdio IPC，没有新增日志服务端口。ASR 记录引擎实际喂入的 PCM 字节数、帧数、SHA-256 及参数，不记录音频。模型请求是调用实参，不包含鉴权头；失败请求不据此宣称服务端已收到。窗口内试录区可自动记录可信输入事件中的插入段，外部应用未回读。日志正文沿用 `history_enabled/history_days`；用量表不保存正文。

## 4. 退出码

| 码 | 含义 |
|---|---|
| `0` | 命令成功；门禁表示全部通过 |
| `1` | 检查失败；门禁表示存在失败场景 |
| `2` | 用法/环境错误；门禁表示运行异常、证据不足或必需场景未完成 |
| `130` | 用户中断 |

`sm gate` 会原样返回 `validation/verify.py` 的退出码，不把失败映射为成功。具体语义：

- `gate logic` 执行当前工作区测试，不接受 `--evidence`。
- `gate synthetic|device|human` **必须显式传 `--evidence`**，只判定已有证据；报告记录 `judgement_mode=evidence-judgement`、`evidence_source`、`evidence_declared_at`、`evidence_files` 与 `product_version`。
- `doctor`/`status` 在会话库损坏或不可读时返回 2；首次使用没有数据库不算故障。
- `bench` 空批次、缺少结果文件或任一轮失败返回 1；参数/素材无效返回 2；预算不足或缺价目返回 2。
- `mic --asr` 的上游识别失败返回 2，不再以 0 结束。
- `rescore` 无样本或全部样本无效返回 2；部分失败在输出中标明失败率。
- `key status` 在没有凭证或无法解密时返回 2；`key verify` 鉴权未通过返回 1。`key set` 缺源/双源、`key forget` 无 `--yes`、`key import-legacy` 旧配置缺失均返回 2。
- `history backup` / `history recover` 遇到目录或文件已存在返回 2。
- `history audio` 无保留音频或目标文件已存在返回 2；`history delete` 无 `--yes`、目标不唯一、库损坏/缺失或会话不存在返回 2 且不写库；`history organize` 无 `--yes`、历史未启用、无凭证、门控 block 或云端失败返回 2。
- `session` 无运行实例或通道不可用返回 2；`start` 无 `--yes` 在连接前即返回 2；动作被核心拒绝返回 1。`uia info` 非 Windows 返回 2，UIA 不可用返回 1。
- `bench http` 无 `--yes` 为计划模式返回 0；`bench local` 缺 `--model` 或解释器不存在返回 2。

## 5. 输出约定

- 默认是人类可读文本；`--json` 输出机器可读对象（`status`、`doctor`、`evidence`、`history`、`export`、`report`、`rescore`、`docs`）。
- `history` 的查询/检查/保全/恢复/音频导出子命令只读打开 SQLite，不写产品历史；`delete`/`organize` 是显式变更入口，必须 `--yes`，删除前先完整性检查。`export` 始终只读。
- 导出默认写入 `reports/exports/`；CSV 使用 UTF-8 BOM，便于 Excel 打开。
- `report` 默认读取 `VOICEDICT_DATA_DIR`（未设置时为 `%LOCALAPPDATA%\Voicedict`）；可用 `--db` 显式指定，用 `--out` 指定输出目录。库缺失或损坏时直接报错，不回落到个人默认库。
- `report` 输出 `<out>/dist/index.html` 与 `<out>/data.json`，并在 JSON 结果中返回实际使用的 `db` 与 `out`。

## 6. 安全约束

1. `bench realtime/warm` 必须带 `--yes` 才会调用云端，避免误触发付费音频；`bench http` 无 `--yes` 仅显示计划，带 `--yes` 才发送；三者请求前都按 `validation/pricing.json` 预留预算，超限直接拒绝。`bench local/compare-local` 纯本地/离线，无需 `--yes`。
2. `mic --asr` 必须同时给 `--save`；音频由用户显式指定路径，不静默落盘。`history audio` 同样只写用户指定的新文件，拒绝覆盖，音频不进日志/报告。
3. `history`/`export` 不打印 API Key；凭证只显示来源（`env`/`store`/`missing`）、可解密状态与来源域，不打印 Key。`key set` 只接受 `--file`/`--stdin`，密钥不作为命令行参数（进程列表可见），输出永不回显。
4. 会话库损坏时先 `history check` / `history diagnose`，再用 `history backup` 做 SQLite 一致性保全，需要抢救数据用 `history recover --out <新库>`；禁止直接删库重建或就地改库。`history delete` 在库损坏/缺失时拒绝执行，自动备份校验失败则不删除。`history organize` 是付费产品调用，必须 `--yes`，门控 block 不改正文，已发生的调用用量保留。
5. `report` 会把真实听写正文写入本地 HTML；对外发布前检查站点访问策略与隐私模式。
6. CLI 不提供发布命令；发布走 Sites 工具并单独确认访问范围。
7. `key verify` 会发起一次真实云端请求，必须显式 `--yes`。
8. `clipboard test` 会创建受控窗口、临时改写剪贴板并注入测试输入，必须显式 `--yes` 且事先取得用户同意；不把它当作离线门禁。
9. `polish-test` 只接受 `validation/runs/` 下本地 TTS 语料回放报告，并把识别文本发给百炼；每条请求前按固定快照预留预算，音频与用户历史均不读取。
10. `session start` 启动真实麦克风采集，必须显式 `--yes` 且事先取得用户授权；控制管道 DACL 仅允许当前用户，白名单为 `status/start/stop/cancel/history.delete/history.organize`，不暴露配置、凭证或其他历史接口。两项历史变更在管道和核心均校验确认与目标。

### 历史变更的一致性与回执

`history delete/organize` 先校验授权和参数，再获取与核心共用的单实例占位。默认数据目录沿用旧核心占位名，自定义目录按路径哈希隔离。核心必须在打开存储前占位；离线 CLI 持有占位直至操作结束，打开 `History` 时设 `purge_on_open=false`。已占位时只尝试向对应数据目录的核心转发；旧核心不支持、通道缺失、权限不足或超时都返回非零，禁止回退直写、自动重试或自动重启产品。

成功 JSON 包含 `execution=runtime|offline`。删除增加 `backup`（`<数据目录>/backups/history-delete-<唯一编号>`，含经 quick_check 校验的 SQLite 一致性快照与本次待删录音）、`deleted_sessions/deleted_calls/deleted_audio`、`db_committed`、`audio_failures`。备份为含正文的本地保全数据，不随本次删除清除，需用户另行管理。数据库提交后才清理缓存和录音；录音部分删除失败返回 2，回执保留真实完成数量、未删录音路径与备份位置，不把部分完成报告为成功。

整理通过已有门控后，以原记录修订值执行更新，不插入已删会话；并发删除或修改时返回冲突。严格写入失败不更新缓存、不返回成功。已发生的调用记录独立保存，门控拦截或会话更新失败不抹掉真实费用记录。当前活动会话不可变更，听写期间不可清空全部历史。运行中成功变更发出无正文的 `history-changed` 事件，桌面刷新历史与用量，无需重启。

`--timeout` 默认 30 秒，必须为正有限数，仅控制 CLI 等待核心响应。通信中断不表示服务端操作已取消；此时结果未知，应只读查询历史确认，禁止自动重新删除或重发付费整理请求。

## 7. 扩展方式

- 新命令：在 `sm.py` 增加 `cmd_*` 函数与子解析器、离线 CLI 测试及本页的副作用说明。
- 新门禁场景：改 `validation/test_*.py`，同步 `validation/verify.py` 的 `LOGIC_SUITES` 与 `EXPECTED_LOGIC_COUNTS`，否则逻辑层判为 INCOMPLETE。
- 能力变更先更新 `docs/CAPABILITIES.md`，同步核心地图、架构和 Skill；历史报告不重写。全部编辑结束后执行 `docs check` → `gate logic` → `evidence --json`，避免编辑文档使刚跑完的指纹失效。

### 有意不暴露 / 保留独立的能力

审计后明确不进入 `sm` 契约的入口及理由：

- `trace.receiver`（UI 试录框可信输入事件）：CLI 无法产生可信渲染端事件，暴露等于伪造回执；保持 UI 限定。
- `hotkey.install`：已由 `config set` + `sm app restart` 覆盖，不另加命令。`autostart` 同理：`config set` 写盘，应用启动时同步登录项，`sm guard status` 可核验。
- `validation/device_speech.py` / `validation/human_probe.py` / `validation/human_native.py` 等采集脚本：保留独立 argparse 入口；`sm gate` 只判定不采集是硬边界，这些是授权采集入口。
- `validation/sweep_paid.py`、`validation/real_acceptance.py`（硬编码批次）、`validation/hold_hotkey.py`、`scratch/audio-sessions.ps1`、`validation/analyze_usage.py`：一次性/研究脚本，不属于 `sm` 契约。

## 8. 可校验的核心契约

`python sm.py docs contract --json` 从当前源码读取下列契约，始终输出 JSON；不读取用户配置、历史、凭证或设备，也不写文件。`docs check [--json]` 保留链接/代码路径检查，另检查本节唯一 JSON 块与源码一致，以及核心、桌面与 lockfile 产品版本一致。退出 1 表示引用或契约漂移；JSON 新增 `contract_errors` 和当前 `contract`，原 `files/checked/missing` 字段保留。

`commands` 的键覆盖全部顶层命令，数组覆盖其位置参数动作（无动作则为空）；参数详情仍以 `<命令> --help` 和本页总表为准。本契约不自动理解任意说明文字，也不验证所有选项。更新时先审查源码变化，再同步本块，不机械覆盖来掩盖意外行为变更。`defaults` 是新配置的源码默认值，不是工作区配置文件、已保存用户配置或运行态；当前固定快照文本校对属于可选配置，不能代替默认 `qwen-flash`。发布版本变更时，重新构建、安装和核验完整产物。

<!-- sm-contract -->
```json
{
  "versions": {
    "core": "1.0.0",
    "desktop": "1.0.0",
    "lock": "1.0.0",
    "lock_package": "1.0.0"
  },
  "defaults": {
    "engine": "stream",
    "stream_model": "qwen-audio-3.1-asr-flash-message",
    "sync_model": "qwen3-asr-flash",
    "mode": "quick",
    "polish_model": "qwen-flash",
    "polish_timeout": 2.0,
    "local_cloud_fallback": true,
    "local_refine": false,
    "language": "zh",
    "sample_rate": 16000,
    "blocksize_ms": 40,
    "vad_ms": 800,
    "max_seconds": 120,
    "mic_warm": false,
    "mic_preroll_ms": 150,
    "mic_tail_ms": 200,
    "hud_hide_delay_ms": 150,
    "local_interim_interval": 0.3,
    "history_days": 30,
    "retain_failed_audio": false,
    "numeric_guard": "equivalent"
  },
  "logic": {
    "total": 392,
    "suites": {
      "validation.test_regressions": 20,
      "validation.test_product": 95,
      "validation.test_cli": 108,
      "validation.test_audit": 4,
      "validation.test_optimization": 7,
      "validation.test_local_fallback": 26,
      "validation.test_local_experience": 28,
      "validation.test_clipboard_compat": 13,
      "validation.test_trace": 29,
      "validation.test_polish_switch": 7,
      "validation.test_clipboard_owner": 8,
      "validation.test_history_mutations": 29,
      "validation.test_deployment": 10,
      "validation.test_history_recovery": 8
    }
  },
  "commands": {
    "app": [
      "restart",
      "status",
      "stop"
    ],
    "bench": [
      "compare-local",
      "http",
      "local",
      "realtime",
      "warm"
    ],
    "budget": [],
    "build": [],
    "capabilities": [],
    "clipboard": [
      "check",
      "owner-check",
      "test"
    ],
    "config": [
      "get",
      "set"
    ],
    "deploy": [
      "check",
      "install",
      "launch"
    ],
    "docs": [
      "check",
      "contract"
    ],
    "doctor": [],
    "evidence": [],
    "export": [],
    "gate": [
      "device",
      "human",
      "logic",
      "synthetic"
    ],
    "guard": [
      "disable",
      "enable",
      "status",
      "verify"
    ],
    "history": [
      "audio",
      "backup",
      "check",
      "costs",
      "delete",
      "diagnose",
      "list",
      "organize",
      "recover",
      "restore",
      "review",
      "usage"
    ],
    "hotkey": [
      "check"
    ],
    "hotwords": [
      "status",
      "sync"
    ],
    "key": [
      "forget",
      "import-legacy",
      "set",
      "status",
      "verify"
    ],
    "local": [
      "configure",
      "launch",
      "live",
      "server-start",
      "server-status",
      "server-stop",
      "test",
      "ui-check"
    ],
    "mic": [],
    "polish": [
      "off",
      "on",
      "status"
    ],
    "polish-eval": [],
    "polish-test": [],
    "report": [],
    "rescore": [],
    "session": [
      "cancel",
      "start",
      "status",
      "stop"
    ],
    "status": [],
    "test": [],
    "trace": [
      "gate",
      "get",
      "list",
      "stats"
    ],
    "uia": [
      "info"
    ],
    "version": []
  }
}
```

## 常驻健康与实时预览
用 `python sm.py trace stats --window 7d --json` 查询最近 24h、7d 或 30d 的计时、失败状态与可用健康采样。缺失值不计入分位数。health.log 及三份轮转文件各限 1 MiB，仅记录组件状态。first_hud_ms 为预览后两次动画帧的回执时间，未收到回执则未知。app status、guard status、deploy check 查看 health。deploy install 会静默恢复原先运行的实例及原热麦设置，须事先取得相应授权，退出状态不启动。Message 使用本机草稿，云端失败时本机候选仅供复制。禁止自动投递候选。
