# 运维手册

## 1. 环境

- Windows 10/11 x64，Python 3.11+，Node.js 20+。
- Python 依赖：`pip install -r requirements.txt`（打包与完整逻辑门禁另需 `requirements-build.txt`，含 PyInstaller 与图标测试所需 Pillow）。
- 开发界面：`cd desktop && npm ci`。
- 默认数据目录：`%LOCALAPPDATA%\Voicedict`；可用 `VOICEDICT_DATA_DIR` 指向隔离目录。
- 本地模型（可选）：SenseVoice int8 2024-07-17 与 `silero_vad_v5.onnx` 默认放在数据目录 `models/` 下，可用 `local_model_dir`、`local_vad_model`、`local_refine_model_dir` 配置；模型不随仓库分发。

```powershell
cd <repo>
python sm.py doctor
```

## 1.1 源码、用户配置与运行态

`python sm.py docs contract --json` 查询源码版本、默认值、门禁数量和命令/动作；它不读用户数据、不访问设备或网络。当前源码为 1.0.0，默认云端 message 模型、快速模式，录音中由本机 SenseVoice 提供草稿预览；默认文本模型是 `qwen-flash`、超时 2 秒，固定 Qwen 3.7 校对是可选试用而非默认。

`config get` 查看有效用户配置；`app status --app PATH` 校验打包核心实际加载回执。修改默认值不会覆盖用户已有设置，写配置也不证明运行实例已加载。`local configure` 默认切到 SenseVoice；显式 `--no-cloud-fallback` 同时关闭文字校对，未指定开关时保留旧值。`local test/live` 强制禁用云端；`local launch`/`app restart` 启动真实产品，可能依配置连接云端和注册热键，须确认后执行。

文档/CLI 更新完毕后依次执行 `docs check`、`gate logic`、`evidence --json`。契约漂移修正必须先审查源码；历史报告不改写，旧证据不重新包装为当前验收。

message 模型的小规模现场验证默认限制为 5 次百炼语音请求：3 次在同一 WebSocket 上连续识别（覆盖立即复用和空闲 5 秒后复用），2 次以实时节奏独立连接回放。记录每次松手后尾延迟、参考稿归一 CER 和 WS 失败数。示例：`python sm.py bench warm --yes --model qwen-audio-3.1-asr-flash-message --idle 5`（3 次）加 `python sm.py bench realtime --yes --models qwen-audio-3.1-asr-flash-message --modes stream --rounds 2`（2 次）。不扩大为多模型矩阵；真人麦克风测试另需用户明确安排。

## 2. 开发运行

```powershell
cd <repo>\desktop
npm run desktop:dev
```

- 主窗口用于设置、历史、用量与设备测试。
- 语音条在录音时出现，不抢焦点；message 模型录音中显示本机 SenseVoice 草稿及句末固化文本，松开后完整音频继续交给百炼并以云端最终稿投递。本机草稿不可用时显示降级提示，不阻断云端识别。整段识别（本地 Qwen / sync）仍只显示紧凑电平和状态条。
- 关闭主窗口或选择“收起到托盘”保留后台热键。窗口和托盘里的“完全退出”都需确认，随后停止核心、热麦和自动恢复。

## 3. 后台常驻

- 已安装版本：从开始菜单启动，或设置里开启“自动启动”（以 `--silent` 注册登录项）。
- 便携版：运行 `SpeakMore-1.0.0-portable-x64.exe --silent`。
- 静默启动只驻留托盘，不显示主窗口；`--show` 强制打开。
- 桌面和守护每 5 秒检查一次。核心退出由桌面重启。确认“完全退出”或 `app stop` 写入 `%APPDATA%\voicedict\guardian.stop`，静默登录和自动恢复都尊重标记。下一次手动打开、已授权的 CLI 启动或重启才解除。升级只恢复原本运行的实例。
- 独立巡检需授权。将 `$app` 设为 `"$env:LOCALAPPDATA\Programs\SpeakMore\SpeakMore.exe"`，运行 `python sm.py guard enable --app $app --yes --json`。任务计划程序中的 `SpeakMore Recovery <SID>` 以当前登录用户的普通权限每分钟检查一次。仅在自启动有效、未主动停机且当前会话无桌面、核心或守护时恢复，10 分钟最多尝试 3 次。不会绕过 UAC 恢复管理员权限。用 `python sm.py guard disable --app $app --yes --json` 注销任务，卸载前也可执行。
- 每分钟闪窗时查 `recovery.launch_mode`。若为 `legacy-powershell`，经授权重复执行上述 `guard enable`。CLI 用 Windows PowerShell 的 Add-Type 将仓库中的 `desktop/RecoveryLauncher.cs` 编译为 `%LOCALAPPDATA%\Voicedict\recovery\SpeakMore.Recovery.exe`，原位更新匹配的旧任务，保留原触发时间，无需重启应用。同名任务身份、动作或频率不符时拒绝修改。确认 `launch_mode=windowless`、`windowless_ready=true`，等下一轮核对 `last_result=0` 和新的 `last_check.at`。
- `guard status` 的 `recovery` 字段独立报告任务注册、匹配、上次结果、巡检时间和最近六条事件。查看 `%APPDATA%\voicedict\recovery.json` 与 `lifecycle.jsonl` 可区分主动退出、命令行停机、升级、系统注销、异常及恢复来源。只有重新启动记录时，无法确认先前退出原因。任务执行成功只表示巡检已完成，仍需核验运行回执。
- 手动检查：`python sm.py guard status --app <SpeakMore.exe> --json`。要求看门狗运行、自启动项指向所选程序、核心回执身份匹配且热键线程就绪；任一条件不满足时返回退出码 1。该检查只读，不启动或重启实例。
- 正式部署：授权后运行 `python sm.py deploy install --package-dir <完整构建目录> --json`。统一安装目录为 `%LOCALAPPDATA%/Programs/SpeakMore`；先校验 setup、主程序、app.asar 和核心哈希，保全旧程序目录及入口信息，再停止实例、调用安装程序、同步桌面/开始菜单快捷方式与 Windows 登录项。保全位于产品 `backups/deployment-*`，不涉及听写历史。
- 1.0.0 正式版使用独立构建目录 desktop/release/SpeakMore-1.0.0，界面标记为 v1.0.0 正式版。
- 0.2.4 正式版：完整构建目录为 `desktop/release/SpeakMore-0.2.4`，机器版本 `0.2.4`，界面标明“正式版”。发布记录见 封版说明（本地资料，未上传）；正式包仍通过 deploy install 安装，不把 release 子目录设为登录入口。
- 数据恢复：先 history check/diagnose/backup，`history recover --out NEW.sqlite3 --from-export DETAILS.json` 合并确认来源，核对 recovered 与 lost（损坏总数未知时为 null）。`history restore --from NEW.sqlite3 --yes` 仅离线执行，自动保全旧库和 WAL/SHM；不删除原库重建。已有 history-pending 自动纳入 recover。旧进程在损坏期间只放内存的记录不保证可找回，后续版本会应急落盘并明确告警。
- 图标：`sm build --icons-only` 生成高清 PNG 和九种尺寸 ICO，完整构建自动执行。正式快捷方式绑定安装目录外置 resources/speakmore.ico，不删除系统全局图标缓存。
- 入口验收：`python sm.py deploy launch --entry desktop --json`（另有 start-menu/login）。启动后核验安装文件、实际核心身份、版本、已加载 hotkey/trigger/hotkey_hold_ms、热键线程和单个守护进程；`python sm.py deploy check --json` 是只读手动检查。直接注册表和 Windows StdRegProv 必须相符，开发版登录项必须不存在；不一致返回失败，禁止据“配置正确”推断系统登录会启动新版。旧构建不作为正式启动入口。
- 自动恢复验收：授权后用 `python sm.py guard verify --app "$env:LOCALAPPDATA\Programs\SpeakMore\SpeakMore.exe" --target desktop --yes --result-file NEW.json`，另以 `--target core` 验证核心重启。要求统一安装、近期空闲回执、实时通道确认空闲及核心身份一致。只按进程创建身份模拟故障，CLI 不主动拉起，等待最多 60 秒检查守护恢复及新热键回执。不录音或注入输入。
- 使用 `deploy install` 时保留空闲实例，由 CLI 备份、停止并恢复。直接运行其他构建前先确认完全退出旧实例。

## 4. 凭证

解析顺序：DPAPI 凭据 > 进程环境变量 > HKCU/HKLM 持久环境变量。

- 支持 `DASHSCOPE_API_KEY` 和 `BAILIAN_API_KEY`。
- 设置页显示凭证来源；不会把 Key 返回渲染进程或写入日志。
- `sm doctor` 与产品复用同一 `KeyStore` 解析逻辑，只显示来源与状态，不打印 Key。
- 三态要分清：**发现凭证**（找到来源）、**可解密**（能读出明文）、**云端鉴权通过**（真实请求被接受）。
- `sm key status` 给出前两态和来源域（process / registry）；`cloud_auth` 字段在未跑 `verify` 前恒为 `not_verified`。
- `sm key verify --yes` 会发起一次最小鉴权握手（不发送音频），失败返回 1；属于外部调用，需先取得用户同意。
- `verify` 的结果写入 `%LOCALAPPDATA%\Voicedict\key-verification.json`，之后 `sm key status` 显示“云端鉴权 accepted（时间）”。删掉该文件即可回到未验证状态。
- `sm key set --file <路径>`（或 `--stdin`）把密钥写入 DPAPI 存储；密钥不作为命令行参数（进程列表可见），输出只含 saved/source，永不回显。`sm key forget --yes` 删除存储；`sm key import-legacy` 从 `~/.bailian/config.json` 导入，文件缺失返回 2。
- 不要把 Key 写入仓库、`config.json`、报告或看板。

## 5. 麦克风

```powershell
python sm.py mic                    # 不带录音选项时只列设备
python sm.py mic -d 1 -s 6          # 录 6 秒，显示电平/频谱/判断
python sm.py mic -d 1 --save validation\runs\mic.wav --asr   # 未给 -s 时默认 5 秒
```

- `--save` 或 `--asr` 一旦出现就进入录音流程，不会退化成只列设备。
- `--asr` 必须同时给 `--save`；上游识别失败时命令返回 2。
- 秒数必须是大于 0 的有限数，设备号必须是有效整数。

排障顺序：

| 现象 | 先查 | 处理 |
|---|---|---|
| 没有信号 | `sm mic` 先列设备，获准后 `sm mic -s 6` 查电平；核对 Windows 输入权限 | 换设备/插孔，确认未被静音或占用 |
| 只有底噪/噪声 | 高频占比、环境声源 | 关闭外放、换近讲麦克风、检查插头 |
| 削波严重 | 峰值接近 32768 | 降低输入音量/增强，离麦克风远一点 |
| 蓝牙麦克风无数据 | 设备是否被手机占用 | 断开手机、重新配对、改用 USB/有线 |
| 录到视频/直播声 | 房间声源 | 暂停外放，使用耳机麦克风 |
| 录音中途卡死 | 是否插拔过设备 | 重新开始会话；产品侧看门狗会结束无数据会话 |

独立测试工具是 `miccheck.py`，不经过热键、投递和门禁；换设备时先跑它。

Windows 弹窗 “Python-CFI error” 是 sounddevice 0.5.x 的结束回调缺陷（删除播放路径从未赋值的属性，异常发生在 cffi 回调里）。产品已在 `vdict/sounddevice_compat.py` 内把该回调改成容错实现，播放统一走 `OutputStream`，不再使用 `sounddevice.play()`；再次出现该弹窗说明新代码没被加载。

## 5.1 基准与重评

```powershell
python sm.py budget
python sm.py bench warm --yes --model qwen-audio-3.1-asr-flash-message --idle 5
python sm.py bench realtime --yes --models qwen-audio-3.1-asr-flash-message --modes stream --rounds 2
python sm.py bench http                    # 无 --yes：只显示请求计划，零请求零费用
python sm.py bench http --yes --limit 3 --max-calls 3 --max-cost 0.01
python sm.py bench local --model Qwen3-ASR-1.7B-Q8_0 --limit 3
python sm.py bench compare-local
python sm.py rescore
```

- `bench http` 包装 `bench_asr_http.py`（HTTP 一次性/异步转写，filetrans 模型必须 `--mode async`）；`bench local` 包装 `bench_local.py`，纯本地不调云端，`--python` 指定隔离 venv 解释器（默认探测 `~/asr-local/venv/Scripts/python.exe`，不存在返回 2）；`bench compare-local` 离线运行 `validation/compare_local.py`，产出 `reports/local-vs-cloud.json`。

- 基准音频已迁入 `validation/assets/`，不依赖项目外路径。
- 凭证解析复用产品：环境变量（`DASHSCOPE_API_KEY`/`BAILIAN_API_KEY`）→ `KeyStore` → 旧 `~/.bailian/config.json` 兜底。
- **请求前预算预留**：单价来自 `validation/pricing.json`（冻结的官方价目页快照，带 source 与 price_date），台账 `validation/budget.jsonl` 只追加不退款，跨进程锁 `validation/budget.lock` 防并发超支；没有已验证单价的模型直接拒绝调用。
- `bench` 返回 2 表示参数/素材无效或预算不足；返回 1 表示任务失败、无文本或没有结果文件；只有全部成功才返回 0。
- 每次基准运行写 `validation/runs/<ts>-bench/result.json`（逐轮明细、参考稿、音频 sha256、预留费用）。
- `rescore` 输出原始 CER、ITN 归一 CER、有效样本数、失败率与逐项结果；“最佳样本”只代表单条最高分，不是整组准确率。
- 参考稿绑定顺序：结果文件内 `reference` → 音频 sha256（`validation/assets/manifest.json` 或语料哈希）→ 时长回退（弱绑定，单列且不计入组级 CER）。
- `rescore` 没有样本或全部样本无效时返回 2，视为未完成评估。

### 5.2 常驻热麦极致模式（可选，改变隐私边界）

默认麦克风仅在会话期间采集。追求"按键即采集、说话前 ~100ms 音频不丢"的极致体验可开启常驻热麦：

```powershell
python sm.py config set --set mic_warm=true --set mic_preroll_ms=150
```

- 写盘后需重启桌面应用生效；`sm app status` 回执可核实加载。
- 开启后麦克风硬件常开（Windows 占用指示灯常亮），环境音持续进入**仅内存**的预滚环形缓冲（`mic_preroll_ms`，0–500ms，默认 150）；只有按下热键 attach 会话时音频才进入会话缓冲并可能按既有配置上传/落盘，不按键绝不保存。预滚会含按键前极短一段音频。
- 热麦不可用或流停滞（>2s 无帧）自动回退按会话冷启动；设备热插拔后空闲看门狗重开常驻流。
- 关闭：`python sm.py config set --set mic_warm=false`（重启生效），恢复仅会话期间采集。
- 真人按键丢音/延迟需实际说话确认；离线测试不构成 device/human 门禁。

## 6. 历史、完整性与导出

```powershell
python sm.py history check --json
python sm.py history diagnose --json
python sm.py history list --limit 20
python sm.py history usage
python sm.py export --format both
python sm.py history backup
python sm.py history recover --out scratch\recovered.sqlite3
python sm.py history audio --session-id <id> --out scratch\failed.wav
python sm.py history delete --session-id <id> --yes
python sm.py history organize --session-id <id> --yes
```

- 查询/检查/诊断/保全/恢复/音频导出只读打开 `history.sqlite3`，不会写产品历史；`delete`/`organize` 是显式变更入口，必须 `--yes`。
- `history audio` 把失败保留音频复制到用户指定新文件，拒绝覆盖；无保留音频返回 2；音频不进日志/报告/看板。
- `history delete` 校验完整性并自动备份数据库和待删录音，备份失败则不删除；回执 `backup` 指向数据目录下 `backups/history-delete-<唯一编号>`。`--session-id` 仅删该会话、关联调用和录音；`--all` 清空全部。备份含正文/录音，不随删除清除，由用户另行管理。
- `history organize` 对单条历史发起付费云端重整理（产品调用，不走 bench 预算）；门控 block 不改会话正文，已发生的调用用量保留。写入/用量记录失败或并发冲突返回非零，不报告成功。
- 两项变更在运行中由核心使用已加载配置同步缓存并通知桌面刷新；未运行时持有核心占位、使用已保存配置且不自动清理过期数据。旧核心或通道故障拒绝变更，不回退直写、不自动重启。当前活动会话及听写期间清空操作拒绝。`--timeout` 默认 30 秒，超时结果未知，只读查询确认，不自动重复付费请求。
- 录音清理部分失败返回非零，JSON 中 `db_committed`、真实删除数量、`audio_failures` 和 `backup` 说明完成范围，不应据退出失败认定数据库未改变。
- `history check` 执行 `PRAGMA quick_check`；损坏或不可读返回 2，`doctor`/`status` 同步进入故障状态。
- `history diagnose` 是只读体检：journal_mode、page_size、page_count、freelist，以及主库/WAL/SHM 的大小与修改时间。
- 首次使用没有数据库是正常状态，不算故障。
- `history backup` 用 SQLite backup API 导出一致快照（校验 quick_check 与行数），并保留 `raw*` 主库/WAL/SHM 取证副本；原库不被修改。
- `history recover --out <新库>` 把可读行恢复到新文件，输出 recovered/lost 计数；原库只读，不提供就地修复。
- 2026-10-20 的隔离实验（`validation/db_corruption_lab.py`）表明：产品自身的并发写无法复现损坏，能复现的是主库文件被外部覆盖或截断。遇到损坏先保全再排查，**禁止删库重建**。
- 默认保留 30 天；音频默认不保存。
- 开启“失败录音保留”后，失败/超时会话的 WAV 保留 7 天，路径为 `recovery-audio/`。
- 导出默认写入 `reports/exports/`；CSV 使用 UTF-8 BOM。
- 正文是明文 SQLite；需要更强隐私时不要导出或分享原始数据。

## 7. 看板

```powershell
python sm.py report --open

# 隔离或指定其他库
python sm.py report --db C:\path\to\history.sqlite3 --out scratch\report
```

- 默认输入：`VOICEDICT_DATA_DIR`（未设置时为 `%LOCALAPPDATA%\Voicedict`）下的 `history.sqlite3`，以及 `validation/runs` 的 JSON 证据。
- `--db` 显式指定会话库；缺失或损坏时返回 2，**不会**回退到个人默认库。
- 输出：`<out>/dist/index.html` 与 `<out>/data.json`，JSON 结果会回显实际 `db` 与 `out`。
- 页面自包含，无 CDN、无外部请求；数据内嵌。
- 发布快照不可变，数据更新后需要重新构建并发布新版本。
- 对外发布前确认访问策略；看板可能内嵌真实听写正文，CSS 模糊不等于脱敏。本次文档维护不查询或修改线上站点。

## 8. 打包

```powershell
cd <repo>
python sm.py build
```

流程：PyInstaller 单文件核心 → Vite/TypeScript 构建 → electron-builder 生成 setup/portable → SHA-256 清单。构建默认使用 Electron 官方下载源；国内网络可自行设置 `ELECTRON_MIRROR` 与 `ELECTRON_BUILDER_BINARIES_MIRROR` 环境变量指向镜像。

输出：

- `desktop\release\<输出目录>\SpeakMore-1.0.0-setup-x64.exe`
- `desktop\release\<输出目录>\SpeakMore-1.0.0-portable-x64.exe`
- 同目录 `SHA256SUMS.txt`

已有完整依赖时用 `python sm.py build --offline --output <新目录>` 复用本机运行时；目标目录必须不存在，避免覆盖正在运行的版本。打包不会自动安装或发布；用 `python sm.py deploy install --package-dir <新目录> --json` 安装。安装命令会核验包并在核心空闲时停止旧实例，安装完成后自动恢复升级前正在运行的客户端。可用 `python sm.py local launch --app <新目录>\win-unpacked\SpeakMore.exe` 打开构建。

用户明确要求管理员后台运行时，先正常退出旧实例，再执行 `python sm.py local launch --app <新目录>\win-unpacked\SpeakMore.exe --elevated --background`。该命令走 Windows runas，UAC 必须由用户确认；不会修改安全策略、创建计划任务或更改开机启动。启动请求成功不等于实际令牌已提升，需以 `sm hotkey check --pid <主进程> --pid <核心进程> --json` 核对。

## 9. 常见故障

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 按热键没反应 | 组合键被其他程序占用 | 看 `hotkey_warning`；换组合键或关闭冲突程序 |
| 仅管理员终端中热键或输入无效 | 终端与 SpeakMore 权限级别不同 | `sm hotkey check --pid <核心PID> --pid <终端PID> --json` 对比；优先使用普通权限终端，必须在管理员终端输入时手动以管理员身份重开 SpeakMore，UAC 由用户完成 |
| 长按后重复粘贴 | 系统级预留失败或旧版本 | 用 0.2.1+；确认 `RegisterHotKey` 返回 `reserved=true` |
| 文字没落到输入框 | 焦点变化、控件不可编辑、目标程序无 UIA | 保留文本手动粘贴；用 `uia.info` 查看候选 |
| 剪贴板内容丢失 | 备份不完整被拒绝写入 | 产品保留文本不粘贴；检查后手动复制 |
| 识别很慢 | 云端拥塞、连接重建 | 查看 calls 的分段耗时；必要时重试 |
| 识别结果为空 | 只录到底噪、声音太小、设备错误 | 用 `sm mic` 定位采集端 |
| 未识别人声 | VAD 未切出人声，或本地完整上下文恢复仍只有空白/标点 | 用 `sm local live --seconds 30 --rounds 3` 连续复测；在 `trace get` 查看 `attempts.local_diagnostics`，区分零语音窗口、低信号、非人声事件与模型无文字，不把音乐识别边界当成进程故障 |
| 看板打不开 | 未生成或路径被移动 | 运行 `python sm.py report --open` |

Windows Terminal 默认的 `Ctrl+Shift+V` 粘贴绑定不等于已证明的全局热键冲突；先区分没有录音/预览与识别后投递失败。当前触发方式是按住 `Ctrl+Shift+V` 说话，松开投递。终端里只投递文字，不自动按 Enter 或执行命令。

## 10. 升级与回滚

1. 退出托盘实例并备份 `%LOCALAPPDATA%\Voicedict`。
2. 安装新版本，先跑 `python sm.py doctor` 与 `python sm.py gate logic`。
3. 用 `sm mic` 做一次设备自检，再做一轮真实听写。
4. 回滚：卸载新版本，安装旧安装包；数据目录保持兼容，但旧版本可能不认识新配置迁移提示。
5. 不要删除用户历史来“解决”升级问题；先备份再排查。

## 松手漏尾音

先查 `python sm.py config get --key mic_tail_ms` 和运行回执中的同名字段。默认 200 ms，0 禁用，最大 500 ms。增大时会延后定稿，且补录内容也可能上传。只调整尾音无需修改热麦、起录长按或云端断句。按 [CLI 速查](CLI.md) 写盘后，获准重启并核对运行回执。链路中的 `mic_tail_audio_ms` 是补录阶段实际新增的音频时长，缺失时检查触发方式及是否达到最短时长。

## 预览与恢复核验
客户端启动时将旧配置同时保存的 100 ms 分块和 1.2 秒临时解码间隔按旧默认值处理，在内存中切换到 40 ms 和 0.3 秒。前两秒后临时解码间隔至少 0.6 秒。热麦开关保持原样。运行回执显示实际参数。
每 5 秒检查控制管道、热键消息循环、麦克风与历史库。健康日志每分钟及异常变化时采样，轮转后只能统计保留下来的样本。失败三次后空闲修复，热麦连续两秒无帧先尝试重扫。热键预留失败仍可由钩子捕获，查看 reserved 与 reserve_error。请勿将进程存活作为可用性证明。
升级时使用与当前实例相同的权限。部署前核对空闲状态，备份目录中的 runtime.json 记录原状态。已退出的客户端保持退出。恢复失败查看 restored、check 和 health，勿绕过主动退出标记。升级、实机、云端和输入验证均需各自授权。
