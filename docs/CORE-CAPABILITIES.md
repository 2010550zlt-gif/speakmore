# SpeakMore 核心能力地图

本文按用户工作流拆解 SpeakMore 的核心能力，指向当前实现入口，并标明可操作性与证据边界。实现事实以源码为准，验收结论必须回到对应的 `validation/runs/<id>/report.json`。

## 常驻与退出

关闭窗口保留后台热键。完全退出阻止自动恢复，手动打开可恢复。桌面和守护互相检查，独立计划任务可在两者都停止时补救。查看 `sm guard status --app PATH --json` 的 `guardian`、`recovery` 和 `health`，授权安装或移除巡检见 [运维手册](OPERATIONS.md) 第 3 节。

## 产品主流程

```text
Ctrl+Shift+V 按下
  -> Hotkey/Core 建立会话并捕获目标窗口
  -> 麦克风采集 PCM -> qwen-audio-3.1-asr-flash-message 云端流式通道
  -> SenseVoice 可先显示本机草稿，Qwen 首条有效文字接管预览
  -> 松手后约 150 ms 收框，同时默认补录约 200 ms 尾音，封口后由百炼返回完整定稿
  -> 远端校对关闭：直接采用原文；开启：完整返回并门控 -> 目标复核与剪贴板/Unicode 投递
  -> 会话、调用和结果状态落盘 -> 桌面界面更新
```

Esc 在会话处理中取消；取消不投递，也不触发云端回退。Python 核心独占热键、音频、识别、投递和本地持久化，Electron 负责窗口、托盘和展示。进程与事件协议详见 [ARCHITECTURE.md](ARCHITECTURE.md)。

可通过 `sm config` 将 `hotkey` 设置为无修饰键的空格（`vk=32`）和 `trigger=hold`。长按 `hotkey_hold_ms`（默认 400 ms）后开始录音，松手后按 `mic_tail_ms` 补录；短按补回普通空格键。等待期间继续打字会先补回空格并取消录音触发，切换窗口则丢弃等待操作；组合键保留普通行为。单独空格不支持 toggle。

`qwen-audio-3.1-asr-flash-message` 通过 WebSocket 持续接收完整音频并返回中间结果。录音时本机草稿可先显示，云端首次有效文字接管预览。松手补录后，快速模式只自动投递云端定稿。云端失败时，通过质量检查的本机候选可手动复制。

## 能力分解

正式安装使用 `sm deploy install --package-dir DIR`；`sm deploy check` 手动核对安装哈希、桌面/开始菜单/真实登录项及守护目标和已加载热键。授权故障验证用 `sm guard verify --app PATH --target desktop|core --yes`，要求统一安装且空闲，检查自动恢复的新核心身份；不替代物理长按空格验收。

升级沿用同一用户历史库；版本产物不携带个人链路数据。缺旧记录时先 history check/diagnose/backup，再 recover 到新文件核对来源与数量；restore 仅在离线且备份后激活。界面与 deploy check 明确报告数据库不可用；后续会话尝试应急落盘，不把内存暂存冒充持久保存。

| 能力 | 用户可完成的任务 | 实现入口 | 当前边界 |
|---|---|---|---|
| 快捷键听写 | 按住说话、支持增量结果时预览、松开投递；Esc 取消 | `vdict/core.py`、`vdict/audio.py`、`vdict/native.py` | Windows x64；设备、权限和目标应用焦点会影响实际体验 |
| 常驻热麦极致模式 | 可选 `mic_warm`：按键零冷启动、预滚减少前导音丢失 | `vdict/audio.py` `WarmMicrophone`、`sm config set --set mic_warm=true` | 默认关闭；开启即麦克风常开、占用灯常亮，预滚仅内存、不按键不落盘，须明确接受隐私边界变化 |
| 云端默认识别 | 默认使用 `qwen-audio-3.1-asr-flash-message`；录音中云端流式中间结果上屏（本机 SenseVoice 草稿作首包前/降级回退），松开后百炼完整录音定稿 | `vdict/config.py`、`vdict/providers.py`、`desktop/hud.html` | 云端调用可能产生费用；中间结果可修订；真人连续语音仍待验收 |
| 本机实时识别 | 可切换 SenseVoice + silero VAD；支持语言配置和分段预览 | `vdict/local_stream.py`、`vdict/providers.py` | 需安装模型/原生依赖；自动异常检测不能发现普通错字 |
| 空结果诊断与本地恢复 | 松手后对空/纯标点定稿做一次有界本地原始上下文恢复；仍无有效文字时提示未识别人声 | `vdict/local_stream.py`、`vdict/providers.py`、`sm local live --rounds` | 不解码低信号块；恢复需模型人声事件及结构校验；音乐/远场人声不保证可转写；无参考稿不估算准确率 |
| 本地复核及回退 | 可选 Qwen 0.6B 音频复核；本地失败时可选同段云端回退 | `vdict/core.py`、`vdict/providers.py`、`vdict/config.py` | 复核默认关闭；回退可能上传音频并产生费用；禁用回退才保证该路径不上传 |
| 远端大模型校对开关 | 听写页或偏好设置关闭后用 ASR 原文，开启后使用远端校对；固定 Qwen 快照使用已测 minimal 最小校对 | `vdict/core.py`、`vdict/providers.py`、`vdict/text_repair.py`、`sm polish` | 默认关闭；面板影响下一次听写；CLI 写盘需重启或指定 app 验证重启；独立 ASR 回退不受影响；远端失败/截断/保护失败回退原文，规则不等于语义证明 |
| 目标定位与投递 | 解析录音开始时的输入框；校验焦点后粘贴或在无法备份剪贴板时 Unicode 输入 | `vdict/uia.py`、`vdict/native.py`、`vdict/service.py` | 焦点变化时保留文本；安全的普通粘贴需完整剪贴板快照 |
| 桌面管理界面 | 管理设置、热键、设备、凭证、历史、用量并查看 HUD；状态栏区分热键已预留、降级监听、未就绪和 Web 预览 | `desktop/main.cjs`、`desktop/preload.cjs`、`desktop/src/main.tsx` | Electron 桌面状态来自核心安装结果；Vite 浏览器预览不连接 Python、不保存、不录音，也不监听全局热键 |
| 历史与隐私 | 查询、整理、导出会话；查看用量；选择是否保留失败音频；CLI 导出保留音频、显式删除、付费重整理 | `vdict/storage.py`、`sm.py` 的 `history`/`export` | SQLite 正文为明文；默认 30 天清理，音频默认不保存；删除/重整理需 `--yes`，重整理门控 block 不落库 |
| 凭证管理 | 从文件/stdin 写入 DPAPI 凭证、删除存储、导入旧百炼配置 | `sm key set/forget/import-legacy`、`vdict/storage.py` `KeyStore` | 密钥永不作为命令行参数、永不回显；`forget` 需 `--yes` |
| 运行中会话控制 | 不经 UI 查询/开始/停止/取消当前实例会话 | `sm session`、`vdict/control.py` | 命名管道仅当前用户；`start` 启动麦克风采集需 `--yes`；无实例退出 2 |
| 费用核算 | 按日/模型查看真实用量与原价估算，导出本地元数据账本 | `sm history costs`、`vdict/accounting.py` | 回执与录音推算分列；免费额度和实扣未知；`--out` 为当次快照，后续需重跑且不能把重叠快照累加 |
| 链路日志与数字门控 | 对照 ASR 原文、LLM 请求/原始输出、逐项门控、最终选稿及投递实参；等值数字默认放行 | `vdict/gating.py`、`vdict/trace.py`、`desktop/src/TracePanel.tsx`、`sm trace` | 旧字段不补造；外部应用没有正文回读，窗口内试录接收仅为限定范围事件观测；规则不能证明语义正确 |
| 项目诊断与验收 | 检查状态、回归、只读判定已有证据、构建看板和安装包 | `sm.py`、`validation/verify.py` | 四层证据不能互相替代；逻辑通过不是现场可用性验收 |
| 核心契约固化 | 查询源码版本/默认值/测试数量/命令动作，并自动检测 CLI 文档漂移 | `sm docs contract/check`、`validation/test_cli.py` | 只读离线；不把源码默认值当作用户配置或运行态，也不替代语义审查 |

## 操作入口

全部配置可通过 `python sm.py config get` / `config set --file PATCH.json` 读取与修改。识别方案用 `local configure --engine local-http --model Qwen3-ASR-1.7B-Q8_0 --no-cloud-fallback` 切换；本机模型代理用 `local server-start/server-status/server-stop` 管理；桌面进程用 `app status/stop/restart --app PATH` 管理。配置写盘后需重启，管理员实例使用 `--elevated` 并经 Windows UAC，详见 [CLI.md](CLI.md)。

| 需求 | 首选命令 | 会发生什么 |
|---|---|---|
| 了解环境状态 | `python sm.py status` / `doctor` | 读取配置、数据库健康和设备等状态；不发起语音识别 |
| 检查剪贴板读取能力 | `python sm.py clipboard check --json` | Windows 只读枚举格式与备份可行性；不显示正文、不写剪贴板 |
| 诊断约5秒写入阻塞 | `python sm.py clipboard owner-check --json` | 对照所有者窗口消息响应与运行回执；不打开/写入剪贴板，不注入按键；消息响应不等于实际投递测量 |
| 实际验证剪贴板兼容路径 | `python sm.py clipboard test --yes --json` | 临时改写剪贴板、打开受控窗口并注入测试文本；尝试恢复原剪贴板；先取得用户同意 |
| 离线回归 | `python sm.py gate logic` | 跑冻结源码快照里的逻辑测试；不碰麦克风、剪贴板或云端 |
| 评估本地模型回放 | `python sm.py local test --limit 40` | 强制关闭热麦并只回放文件。禁用云端、真实投递和用户历史库 |
| 采集本地实时诊断 | `python sm.py local live --seconds 20` | 默认录麦克风并输出转录诊断；不投递、不保存音频，强制禁用云端；采集前取得同意 |
| 配置本地优先 | `python sm.py local configure --no-cloud-fallback` | 备份并关闭识别回退和远端校对。获准重启后核对运行回执 |
| 低延迟原文 / 远端校对 | `python sm.py polish off/on/status [--app PATH] [--elevated] --json` | 复用 mode；只写盘需重启，指定 app 则验证空闲并按需重启，status 只读核实；面板同名开关影响下一次听写 |
| 诊断热键权限 | `python sm.py hotkey check --pid <核心PID> --pid <目标PID> --json` | 只读比较进程完整性级别、提升状态与 UIAccess；不读取窗口内容、不提权、不注册热键 |
| 后台管理员启动 | `python sm.py local launch --app <SpeakMore.exe> --elevated --background` | 先取得启动/退出授权并退出旧实例，再由 UAC 确认管理员启动；随后核对令牌。启动产品可能依配置连接云端，不属于隔离测试 |
| 排查单条会话链路 | `python sm.py trace get --session-id <id> --json`（列表用 `trace list`） | 只读投影该会话的 ASR 音频元数据与参数、实际模型请求正文（无鉴权头）、原始输出、门控逐项决定、选稿和投递实参；不录音、不投递、不调云端；桌面同口径入口为「链路日志」页 |
| 离线重放数字门控 | `python sm.py trace gate --raw <原文> --candidate <候选> --policy equivalent\|warn\|strict --json` | 仅本地规则判定，不发模型请求；退出 0 表示评估完成，是否拦截看 `decision` |
| 排查用户数据 | `python sm.py history check`、`diagnose`、`backup` | 依次检查、只读诊断并保全；恢复只允许输出到新库 |
| 开启极致采集 | `python sm.py config set --set mic_warm=true --set mic_preroll_ms=150` | 写盘需重启；麦克风常开、预滚仅内存不按键不落盘，须先接受隐私边界；关闭设 mic_warm=false |
| 导出失败录音 | `python sm.py history audio --session-id <id> --out <新文件>` | 只读复制保留音频到指定新文件，拒绝覆盖；无保留音频退出 2 |
| 删除历史 | `python sm.py history delete --session-id <id> --yes`（清空用 `--all`） | 自动一致性备份数据库和目标录音，再删除指定范围；运行核心同步缓存，离线不自动清理其他记录；损坏库/备份失败拒绝 |
| 重整理单条历史 | `python sm.py history organize --session-id <id> --yes` | 付费调用；门控 block 不改正文，用量保留；运行核心同步缓存并刷新桌面；写入失败/并发冲突返回非零 |
| 管理凭证 | `python sm.py key set --file <路径>` / `forget --yes` / `import-legacy` | 密钥只走文件/stdin 写 DPAPI，永不回显；删除需确认；旧配置缺失退出 2 |
| 控制运行中会话 | `python sm.py session status` / `start --yes` / `stop` / `cancel` | 经命名管道转发到核心；`start` 采集麦克风需事先授权；无实例退出 2 |
| 只读 UIA 探针 | `python sm.py uia info` | 检测前台控件文本模式可用性；不触碰剪贴板、不注入输入 |
| HTTP/本地基准 | `python sm.py bench http`（计划）/ `--yes`（付费）、`bench local --model <ID>`、`bench compare-local` | http 无 `--yes` 零请求；local 纯本地需隔离 venv；compare-local 离线产出对照报告 |

详细参数与副作用见 [CLI.md](CLI.md)，操作规程见 [OPERATIONS.md](OPERATIONS.md)。

## 当前验证边界

- 1.0.0 当前 logic 预期 392 项（产品测试 95 项、CLI 108 项、历史变更 29 项、部署 10 项、恢复与图标 8 项）；数量可用 `sm docs contract --json` 查询。可用 `sm guard status --app PATH --json` 核验后台守护。357 项、355 项、281 项、0.2.3 的 273 项与更早封版报告均是历史基线，不证明本次编辑后的源码通过。最新结论必须对应新报告与 `sm evidence --json` 的源码匹配结果。
- 0.2.1 交付 logic 报告：`20261030-release-0.2.1-logic`，当时预期 187 项（已不适用当前源码，保留为当时基线）。
- 本地文件回放和麦克风诊断是能力证据，不自动构成 synthetic、device 或 human 门禁。
- `sm evidence --json` 显示的 synthetic/device/human 历史 PASS 与当前源码不匹配，不能作为当前版本通过结论。
- 没有标注参考稿时不能宣称识别准确率提升；TTS 语音不是真人语音，合成按键不是物理按键。
- 用户真实剪贴板测试、麦克风采集、云端调用、安装/发布均是有副作用操作，需单独确认；本轮不执行这些操作。

## 文档关系

- [CAPABILITIES.md](CAPABILITIES.md)：完整能力条目、实现位置、已知状态和未实现项。
- [ARCHITECTURE.md](ARCHITECTURE.md)：进程/线程、IPC、数据流、存储与不变量。
- [CLI.md](CLI.md)：命令参数、副作用、退出码和安全约束。
- [VERIFICATION.md](VERIFICATION.md)：门禁、证据契约和基线。
- [speakmore-ops skill](../.qoder/skills/speakmore-ops/SKILL.md)：代理操作流程与硬规则。

## 常驻健康与实时预览
用 `python sm.py trace stats --window 7d --json` 查询最近 24h、7d 或 30d 的计时、失败状态与可用健康采样。缺失值不计入分位数。health.log 及三份轮转文件各限 1 MiB，仅记录组件状态。first_hud_ms 为预览后两次动画帧的回执时间，未收到回执则未知。app status、guard status、deploy check 查看 health。deploy install 会静默恢复原先运行的实例及原热麦设置，须事先取得相应授权，退出状态不启动。Message 使用本机草稿，云端失败时本机候选仅供复制。禁止自动投递候选。

按住模式松手后约 150 ms 收起语音条（`hud_hide_delay_ms`），默认继续录约 200 ms，成功投递不重显，失败仅短暂提示。按键前的 `mic_preroll_ms` 仅作用于热麦，松手后的 `mic_tail_ms` 同时适用于热麦和按次开麦，尾音随录音送交识别。切换模式、显式停止、取消和达到上限均不补录。命令见 `python sm.py capabilities --topic dictation`，说明见 [操作 Skill](../.agents/skills/speakmore/SKILL.md)。
