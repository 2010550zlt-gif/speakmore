# AGENTS.md — SpeakMore（voicedict）代理入口

Windows 下从仓库根目录运行 `python sm.py --help`。开发与运维统一走此 CLI，不另写临时脚本替代。参数、副作用与退出码见 `docs/CLI.md`。

- 启停客户端、录音、输入注入和外部调用须分别取得授权。开启 `mic_warm` 意味着麦克风常开，须用户明确同意；未接入会话的预滚音频只留内存。
- 录音、识别、热键、剪贴板与存储由 Python 核心独占，勿在 Electron 重建。核心 stdout 专供逐行 JSON 通信，日志只走 stderr；改动投递前先查 `docs/ARCHITECTURE.md` 第 7 节的焦点与剪贴板保护规则。

## 先读（按序）

1. `docs/README.md` — 文档中心、目录结构、CLI 与项目 skill
2. `docs/CAPABILITIES.md` — 能力、实现入口、证据与未落地边界
3. `docs/CORE-CAPABILITIES.md` — 核心工作流与操作入口
4. `.qoder/skills/speakmore-ops/SKILL.md` — 代理工作流与安全规则

## 操作与排障

- 版本、源码默认值、CLI 动作和门禁数量查 `python sm.py docs contract --json`。用户配置查 `python sm.py config get`；用 config 的 set 写盘后需重启，文件不能证明实例已加载。
- 模型服务用 local 的 server-start、server-status、server-stop；客户端用 app 的 status、stop、restart。默认安装版在 PowerShell 核验回执：`python sm.py app status --app "$env:LOCALAPPDATA\Programs\SpeakMore\SpeakMore.exe" --json`。
- 开发启动见 `docs/OPERATIONS.md` 第 2 节。仅运行 Vite 不连接核心，不能验证全局热键。隔离测试用 `VOICEDICT_DATA_DIR` 指向独立目录，默认 `%LOCALAPPDATA%\Voicedict` 是用户数据。
- 排障先看桌面「链路日志」或 `python sm.py trace list --limit 10 --json`。查单条时将返回的 `id` 传给 trace 的 get 动作（`--session-id`）。`vdict/trace.py` 只读投影历史，缺失字段保持未知。
- 松手到发出输入看 `python sm.py history list --limit 10 --details --json` 的 `timings.release_to_input_ms`。简表的 `release_to_done_ms` 不含后续校对和投递；发出不等于接收端回读。
- 离线复现数字保护：`python sm.py trace gate --raw 100种 --candidate 一百种 --json`。看 `decision`，退出码 0 只表示完成评估。

## 授权与数据保护

- `python sm.py clipboard test --yes` 会临时改写剪贴板并注入受控窗口，须先取得同意，不属于离线回归。`python sm.py session start --yes` 会启动麦克风；mic 的 `--asr` 还需上传授权并同时指定 `--save`。
- 云端基准（bench 的 realtime、warm、http）、key verify、hotwords sync、polish-test、polish-eval、history organize 先确认外部调用与费用，再传 `--yes`（bench http 不传时仅显示计划）。不得绕过预算或以大批重跑代替既有证据分析。
- 调查时用户历史库只读。损坏时按 history 的 check、diagnose、backup、recover 顺序处理，`--out` 指向新库，禁止删库重建。restore 仅限离线、备份后显式传 `--yes`。
- history 的 delete、organize 须显式授权并传 `--yes`；运行中由核心同步缓存，离线持有核心占位且不自动清理过期数据。通道异常或旧核心拒绝时不回退直写；超时结果未知，不自动重试。
- 删除前自动备份数据库和目标录音，备份失败则拒绝删除。备份含正文和录音，保留本地且不随删除清除；部分录音删除失败的回执须如实保留。
- key set 只走文件或 stdin，密钥永不回显。链路查询、看板和导出可能含正文，公开发布需单独确认。

## 变更与验证

- 能力变更先更新 `docs/CAPABILITIES.md`，同步稳定文档、`docs/CLI.md` 的 `sm-contract` 和 Skill。稳定文档放 `docs/` 顶层，一次性报告放 `本地文件：docs/history/` 并登记索引；历史报告与失败批次不改写。
- 文档也参与源码指纹。全部编辑结束后依次跑 `python sm.py docs check`、`python sm.py gate logic`、`python sm.py evidence --json`。logic 离线，不碰麦克风、剪贴板、云端或用户历史；仅增删对应测试时调整 `validation/verify.py` 的 `EXPECTED_LOGIC_COUNTS`。
- 门禁结论必须指向 `本地文件：validation/runs/` 下具体批次的 `report.json`，核实状态、退出码与源码匹配。logic 失败查同目录的 `tests.stderr.txt` 和 `tests.stdout.txt`。
- 非 logic 层必须用 `--evidence` 指定已有证据目录，重判不是新采集。logic、synthetic、device、human 不得互相替代，TTS 不等于真人，合成键不等于物理键。
- 提交按主题使用 Conventional Commits（`type: subject` 单行英文），只暂存已审查文件，不混入凭证、用户数据或构建产物；Git 损坏先保全并取得修复授权，不重建仓库强行提交。提交不等于获准推送或发布。
